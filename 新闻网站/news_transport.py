"""Cooperative, public HTTP transport. State is owned by one crawl, not by the server."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
import ipaddress
import re
import socket
from threading import Lock
import time
from urllib.parse import urldefrag, urljoin, urlsplit, unquote
from urllib.robotparser import RobotFileParser

import requests
from public_pipeline import AGENT, USER_AGENT, AcquisitionLog
from article_content import safe_follow_url


class Deferred(requests.RequestException):
    """No further network attempt is appropriate in this run."""
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


def _validate(target):
    if not safe_follow_url(target):
        raise Deferred("invalid_destination")
    try:
        parsed = urlsplit(target)
        if not parsed.hostname or parsed.port not in (None,80,443) or "\\" in parsed.netloc:
            raise Deferred("invalid_destination")
        addresses = socket.getaddrinfo(parsed.hostname, parsed.port or 443, type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
            raise Deferred("invalid_destination")
        return parsed
    except ValueError:
        raise Deferred("invalid_destination") from None
    except socket.gaierror:
        raise Deferred("dns_error") from None


def _seconds(value, default):
    value = str(value or "").strip()
    if value.isdigit():
        return float(value)
    try:
        return max(0, parsedate_to_datetime(value).timestamp() - time.time())
    except (TypeError,ValueError,OverflowError):
        return default


class Rules:
    def __init__(self, text):
        self.parser = RobotFileParser()
        self.parser.parse(text.lstrip("\ufeff").splitlines())
        self.delay = max(.4, self.parser.crawl_delay(AGENT) or 0)
        rate = self.parser.request_rate(AGENT)
        if rate and rate.requests:
            self.delay = max(self.delay, rate.seconds / rate.requests)
        # stdlib versions differ on special characters in Disallow paths.
        # Respect wildcard exclusions in addition to the stdlib decision.
        self.extra = []
        groups = [g for g in self.parser.entries if g.applies_to(AGENT)]
        if not groups and self.parser.default_entry:
            groups = [self.parser.default_entry]
        for group in groups:
            for rule in group.rulelines:
                value = unquote(rule.path)
                if not rule.allowance and ("*" in value or value.endswith("$")):
                    self.extra.append(value)

    def allows(self, url):
        if not self.parser.can_fetch(AGENT,url):
            return False
        parsed = urlsplit(url)
        path = unquote(parsed.path + (("?" + parsed.query) if parsed.query else ""))
        for pattern in self.extra:
            ends = pattern.endswith("$")
            chunks = pattern.removesuffix("$").split("*")
            if not path.startswith(chunks[0]) or (ends and not path.endswith(chunks[-1])):
                continue
            pos = len(chunks[0])
            for token in chunks[1:]:
                idx = path.find(token,pos)
                if idx < 0:
                    break
                pos = idx + len(token)
            else:
                if len(chunks)>1 or not ends or path==chunks[0]:
                    return False
        return True


@dataclass
class Host:
    lock: Lock = field(default_factory=Lock)
    policies: dict = field(default_factory=dict)
    resume: float = 0
    until: float = 0
    pause_reason: str = ""


class Gate:
    def __init__(self, log=None):
        self.log = log or AcquisitionLog()
        self.hosts = {}
        self.guard = Lock()

    def host(self, name):
        with self.guard:
            return self.hosts.setdefault(name, Host())

    def fetch(self, session, url, *, max_bytes, check, remaining, timed_out):
        """Read one public URL with bounded redirects. Robots is fetched without account headers."""
        original = urldefrag(url)[0]
        origin = urlsplit(original)
        limited_to = getattr(session, "_credential_origin", "")
        has_credentials = bool(limited_to or getattr(session, "_credentials_applied", False)
                               or session.auth or any(k.lower() in ("authorization","cookie","x-api-key")
                                                       for k in session.headers))
        visited = set()
        def tick():
            check()
            left = remaining()
            if left <= 0:
                raise timed_out("Source time budget reached")
            return left
        @contextmanager
        def reserve(host):
            while not host.lock.acquire(timeout=min(.15,tick())):
                pass
            try:
                if host.until > time.monotonic():
                    raise Deferred(host.pause_reason or "rate_limited")
                while host.resume > time.monotonic():
                    left = tick()
                    delay = max(0,host.resume - time.monotonic())
                    if delay > left:
                        raise Deferred("host_delay")
                    time.sleep(min(.15,delay))
                yield
            finally:
                host.lock.release()

        def read(client, address, size, kind):
            import insight_memory as memory
            key = memory.page_key(client,address) if kind == "http_requests" and not has_credentials else ""
            conditional, previous = memory.validators(key)
            budget = tick()
            self.log.count(kind)
            read_timeout = min(budget,6)
            extra = {"headers":conditional} if conditional else {}
            result = client.get(address,timeout=(min(budget,6),read_timeout),allow_redirects=False,stream=True,**extra)
            try:
                if result.status_code == 304 and conditional and memory.restore_page(result,previous,size):
                    self.log.count("source_revalidated")
                    return result
                if result.status_code != 200:
                    result._content = b""
                else:
                    raw = bytearray()
                    for chunk in result.iter_content(32768):
                        tick()
                        if len(raw) + len(chunk)>size:
                            raise Deferred("response_too_large")
                        raw.extend(chunk)
                    result._content = bytes(raw)
                    if key:
                        memory.save_page(key,result)
                result._content_consumed = True
                return result
            finally:
                result.close()

        def policy(host, origin_key):
            if origin_key in host.policies:
                rules = host.policies[origin_key]
                if isinstance(rules,str):
                    raise Deferred(rules)
                return rules
            try:
                with requests.Session() as plain:
                    # Do not pick up workstation login credentials for a policy request.
                    plain.trust_env = False
                    plain.proxies.update(session.proxies)
                    plain.headers.update({"User-Agent":USER_AGENT})
                    address = origin_key + "/robots.txt"
                    for _ in range(4):
                        res = read(plain,address,524288,"robots_requests")
                        if res.status_code not in (301,302,303,307,308):
                            break
                        new = urljoin(address, res.headers.get("Location",""))
                        dest = urlsplit(new)
                        if new==address or f"{dest.scheme}://{dest.netloc}"!=origin_key:
                            raise Deferred("robots_unavailable")
                        address = new
                    if res.status_code in (404,410):
                        rules = Rules("")
                    elif res.status_code==200 and not re.search(rb"<(?:html|body|!doctype html)", res.content[:512],re.I):
                        rules = Rules(res.content.decode("utf-8-sig","replace"))
                    else:
                        raise Deferred("rate_limited" if res.status_code==429 else "robots_unavailable")
            except timed_out:
                raise
            except requests.RequestException as exc:
                reason = getattr(exc,"reason","robots_unavailable")
                host.policies[origin_key] = reason
                raise Deferred(reason) from None
            host.policies[origin_key] = rules
            host.resume = time.monotonic() + rules.delay
            return rules

        address = original
        for _ in range(6):
            tick()
            if address in visited:
                raise Deferred("redirect_loop")
            visited.add(address)
            parsed = _validate(address)
            key = f"{parsed.scheme}://{parsed.netloc}"
            if has_credentials and key != (limited_to or f"{origin.scheme}://{origin.netloc}"):
                raise Deferred("credential_scope")
            if origin.scheme=="https" and parsed.scheme!="https":
                raise Deferred("insecure_redirect")
            host = self.host(parsed.hostname.lower())
            with reserve(host):
                rules = policy(host, key)
                if not rules.allows(address):
                    raise Deferred("robots_denied")
                while host.resume > time.monotonic():
                    wait = host.resume - time.monotonic()
                    if wait > tick():
                        raise Deferred("host_delay")
                    time.sleep(min(.15,max(0,wait)))
                tick()
                try:
                    res = read(session,address,max_bytes,"http_requests")
                finally:
                    host.resume = time.monotonic() + rules.delay
                if res.status_code in (429,503):
                    seconds = max(10,_seconds(res.headers.get("Retry-After"),60))
                    host.until = time.monotonic()+seconds
                    host.pause_reason = "rate_limited" if res.status_code==429 else "unavailable"
                self.log.count("http_"+str(res.status_code))
            if res.status_code==200:
                location = listing_refresh(res.content,address)
                if not location:
                    return res
                self.log.count("html_redirects")
                address = location
                continue
            if res.status_code not in (301,302,303,307,308) or not res.headers.get("Location"):
                return res
            self.log.count("redirects")
            address = urldefrag(urljoin(address,res.headers["Location"]))[0]
        raise Deferred("too_many_redirects")


def listing_refresh(content, url):
    """Recognize a publisher's immediate, same-origin, empty HTML redirect page."""
    if len(content)>16384 or b"refresh" not in content.lower():
        return ""
    from bs4 import BeautifulSoup
    soup=BeautifulSoup(content,"lxml")
    if soup.find(["script","form","article","iframe"]) or (soup.body and soup.body.get_text(strip=True)):
        return ""
    tag=soup.find("meta",attrs={"http-equiv":re.compile("^refresh$",re.I)})
    value = str(tag.get("content","")) if tag else ""
    match = re.fullmatch(r"\s*0(?:\.0+)?\s*;\s*url\s*=\s*(.+?)\s*",value,re.I)
    if not match:
        return ""
    target=urldefrag(urljoin(url,match.group(1).strip("\"'")))[0]
    if not safe_follow_url(target) or urlsplit(target)[:2]!=urlsplit(url)[:2]:
        return ""
    return target
