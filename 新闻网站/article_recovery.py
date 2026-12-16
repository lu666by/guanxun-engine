"""Optional article recovery adapted from the standalone research collector."""
import json
import html
import os
import re
import subprocess
import sys
import threading
import time
from difflib import SequenceMatcher
from urllib.parse import parse_qs, quote, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup
import article_content
import crawler_runtime

_BROWSER_LIMIT = threading.BoundedSemaphore(2)

# Public feeds from the previous workbench; country-specific adapters retain
# precedence in the original DR application.
KNOWN_FEEDS = {
    'www.fashionsnap.com': ['https://www.fashionsnap.com/rss.xml'],
    'edition.cnn.com': ['http://rss.cnn.com/rss/money_latest.rss'],
    'article-university.qoo10.jp': ['https://article-university.qoo10.jp/feed'],
    'www.forbes.com': ['https://www.forbes.com/business/feed/', 'https://www.forbes.com/innovation/feed/'],
    'www.aboutamazon.de': ['https://www.aboutamazon.de/news/feed'],
    'www.wortfilter.de': ['https://www.wortfilter.de/feed/'],
    'wortfilter.de': ['https://www.wortfilter.de/feed/'],
    'excitingcommerce.de': ['https://excitingcommerce.de/feed/'],
    't3n.de': ['https://t3n.de/rss.xml'],
    'www.golem.de': ['https://www.golem.de/rss.php?feed=ATOM1.0'],
    'marketing4ecommerce.net': ['https://marketing4ecommerce.net/feed/'],
    'ecommerce-news.es': ['https://ecommerce-news.es/feed/'],
    'www.casaleggio.it': ['https://www.casaleggio.it/feed/'],
    'www.punto-informatico.it': ['https://www.punto-informatico.it/feed/'],
    'www.ansa.it': ['https://www.ansa.it/sito/notizie/economia/economia_rss.xml'],
    'www.ryutsuu.biz': ['https://www.ryutsuu.biz/feed'],
    'ryutsuu.biz': ['https://www.ryutsuu.biz/feed'],
    'www.advertimes.com': ['https://www.advertimes.com/feed/'],
    'advertimes.com': ['https://www.advertimes.com/feed/'],
    'diamond-rm.net': ['https://diamond-rm.net/feed/'],
    'www.diamond-rm.net': ['https://diamond-rm.net/feed/'],
    'business.nikkei.com': ['https://business.nikkei.com/rss/all_nb.rdf'],
    'www.business.nikkei.com': ['https://business.nikkei.com/rss/all_nb.rdf'],
    'xtrend.nikkei.com': ['https://xtrend.nikkei.com/rss/index.rdf'],
    'toyokeizai.net': ['https://toyokeizai.net/list/feed/rss'],
    'www.toyokeizai.net': ['https://toyokeizai.net/list/feed/rss'],
    'diamond.jp': ['https://diamond.jp/list/feed/rss'],
    'www.diamond.jp': ['https://diamond.jp/list/feed/rss'],
    'president.jp': ['https://president.jp/list/rss'],
    'www.president.jp': ['https://president.jp/list/rss'],
    'businessinsider.jp': ['https://businessinsider.jp/feed/index.xml'],
    'www.businessinsider.jp': ['https://businessinsider.jp/feed/index.xml'],
    'wwdjapan.com': ['https://www.wwdjapan.com/feed'],
    'www.wwdjapan.com': ['https://www.wwdjapan.com/feed'],
    'netshop.impress.co.jp': ['https://netshop.impress.co.jp/rss.xml'],
}


def msn_article(session, url, fetch):
    """Recover a syndicated MSN article via the endpoint used by the old app."""
    parts = urlsplit(url)
    host = (parts.hostname or '').lower()
    match = re.search(r'^/([a-z]{2}-[a-z]{2})/.*/ar-([A-Za-z0-9]+)', parts.path, re.I)
    if not (host == 'msn.com' or host.endswith('.msn.com')) or not match: return None
    endpoint = f'https://assets.msn.com/content/view/v2/Detail/{match.group(1).lower()}/{match.group(2)}'
    try:
        result = fetch(session, endpoint)
        if result.status_code != 200: return None
        data = result.json()
        body = str(data.get('body') or '').strip()
        if not body: return None
        source = str(data.get('sourceHref') or '').strip()
        meta = {'@type':'NewsArticle', 'datePublished':str(data.get('publishedDateTime') or ''),
                'publisher':{'@type':'Organization','name':str((data.get('provider') or {}).get('name') or 'MSN')},
                'isBasedOn':[source] if article_content.safe_follow_url(source) else []}
        metadata = json.dumps(meta, ensure_ascii=False).replace('</', '<\\/')
        document = '<html><head><title>' + html.escape(str(data.get('title') or '')) + '</title>'
        document += '<script type="application/ld+json">' + metadata + '</script></head><body><article>' + body + '</article></body></html>'
        response = requests.Response(); response.status_code=200; response.url=url
        response._content=document.encode('utf-8'); response.encoding='utf-8'
        response.headers['Content-Type']='text/html; charset=utf-8'
        return response
    except (crawler_runtime.CrawlCancelled, crawler_runtime.CrawlDeadline): raise
    except (requests.RequestException, ValueError, TypeError, AttributeError): return None


PAGINATION_SUPPORTED_HOSTS = (
    'news.yahoo.co.jp', 'diamond.jp', 'toyokeizai.net', 'president.jp',
    'itmedia.co.jp', 'netshop.impress.co.jp', 'impress.co.jp', 'ascii.jp',
    'mynavi.jp', 'bcnretail.com', 'businessinsider.jp', 'forbesjapan.com', 'gendai.media',
    'nikkei.com', 'xtrend.nikkei.com', 'tsuhanshimbun.com', 'tsuhanshinbun.com', 'logi-today.com',
    'newspicks.com', 'sankei.com', 'asahi.com', 'yomiuri.co.jp', 'mainichi.jp',
    'ryutsuu.biz', 'advertimes.com', 'diamond-rm.net', 'jetro.go.jp',
    'wwdjapan.com', 'netkeizai.com', 'eczine.jp',
)


def follow_pagination(response, session, fetch):
    """Join visible same-article pages from supported publishers (query, _2.html, /2/)."""
    parts = urlsplit(str(response.url))
    host = (parts.hostname or '').lower()
    if not any(h in host for h in PAGINATION_SUPPORTED_HOSTS):
        return response
    # 若当前 URL 已经是后续分页，不再递归拼接
    is_already_subpage = (
        'page' in parse_qs(parts.query)
        or bool(re.search(r'_[2-9]\.html?$', parts.path, re.I))
        or bool(re.search(r'/[2-9]/?$', parts.path))
    )
    if is_already_subpage:
        return response

    soup = BeautifulSoup(response.text, 'lxml')
    current = None
    for selector in ('article', 'main', '#cmsBody', '[itemprop="articleBody"]', '.article-body', '.entry-content', '#main', '#contents'):
        current = soup.select_one(selector)
        if current:
            break
    if current is None:
        current = soup.find('body')
    if current is None:
        return response
    seen = set()
    max_pages = 6 if 'news.yahoo.co.jp' in host else 5
    for page_number in range(2, max_pages):
        candidates = []
        for anchor in soup.select('a[href]'):
            url = urljoin(str(response.url), anchor.get('href', ''))
            candidate = urlsplit(url)
            if candidate.hostname != parts.hostname:
                continue
            # 模式 A: 查询参数 ?page=2
            query_match = (
                candidate.path.rstrip('/') == parts.path.rstrip('/')
                and parse_qs(candidate.query).get('page') == [str(page_number)]
            )
            # 模式 B: 文件名后缀 _2.html (ITmedia / ASCII 等)
            suffix_pattern = re.sub(r'(\.html?)$', f'_{page_number}\\1', parts.path, flags=re.I)
            suffix_match = (
                suffix_pattern != parts.path
                and candidate.path.lower() == suffix_pattern.lower()
            )
            # 模式 C: 路径分页 /2/ 或 /2 (Mynavi 等)
            path_page_match = (
                candidate.path.rstrip('/') == f"{parts.path.rstrip('/')}/{page_number}"
            )
            if query_match or suffix_match or path_page_match:
                candidates.append(url)
        if not candidates:
            break
        url = candidates[0]
        if url in seen or not article_content.safe_follow_url(url):
            break
        seen.add(url)
        try:
            extra = fetch(session, url)
            if extra.status_code != 200:
                break
            next_soup = BeautifulSoup(extra.text, 'lxml')
            if article_content.extract_content(next_soup).access in ('blocked', 'paywall', 'consent_wall', 'regional_restriction'):
                break
            next_article = None
            for sel in ('article', 'main', '#cmsBody', '[itemprop="articleBody"]', '.article-body', '.entry-content', '#main', '#contents'):
                next_article = next_soup.select_one(sel)
                if next_article:
                    break
            if not next_article:
                next_article = next_soup.find('body')
            if not next_article:
                break
            for paragraph in next_article.select('p'):
                current.append(BeautifulSoup(str(paragraph), 'lxml'))
            soup_for_links = next_soup
            for a in soup_for_links.select('a[href]'):
                if a not in current:
                    soup.append(a)
        except (crawler_runtime.CrawlCancelled, crawler_runtime.CrawlDeadline):
            raise
        except requests.RequestException:
            break
    if seen:
        response._content = str(soup).encode('utf-8')
        response.encoding = 'utf-8'
    return response


def resolve_google(session, url, fetch):
    """Use Google's batch execute resolver to recover true publisher URLs from CBMi and other article links."""
    match = re.search(r'/articles/([A-Za-z0-9_-]+)', urlsplit(url).path)
    if (urlsplit(url).hostname or '').lower() != 'news.google.com' or not match:
        return url
    try:
        response = fetch(session, url)
        if response.status_code != 200 or (urlsplit(response.url).hostname or '') != 'news.google.com':
            return url
        soup = BeautifulSoup(response.text, 'lxml')
        node = soup.find(attrs={'data-n-a-sg': True})
        ts, sig = (node.get('data-n-a-ts'), node.get('data-n-a-sg')) if node else (None, None)
        if not (ts and sig):
            node = soup.select_one('c-wiz[data-p]')
            found = re.search(r'(\d{10}),"([A-Za-z0-9_-]+={0,2})"', node.get('data-p', '').replace('%.@.', '[')) if node else None
            if found: ts, sig = found.groups()
        if not (ts and sig) or not re.fullmatch(r'\d{10}', str(ts)) or not re.fullmatch(r'[A-Za-z0-9_-]+={0,2}', str(sig)):
            return url
        art_id = match.group(1)
        context = crawler_runtime.current()
        if context: context.check()
        deadline = getattr(session, '_crawler_deadline', None)
        remaining = min(10, deadline-time.monotonic()) if deadline else 10
        if remaining < 1: return url
        request = f'["garturlreq",[["X","X",["X","X"],null,null,1,1,"JP:ja",null,1,null,null,null,null,null,0,1],"X","X",1,[1,1,1],1,1,null,0,0,null,0],"{art_id}",{ts},"{sig}"]'
        payload = [[['Fbv4je', request, None, 'generic']]]
        res = session.post('https://news.google.com/_/DotsSplashUi/data/batchexecute',
            headers={'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8', 'Referer': url},
            data='f.req='+quote(json.dumps(payload)), timeout=remaining)
        match_res = re.search(r'\\"garturlres\\",\\"(https?://.+?)(?:\\",|\"\s*\])', res.text)
        if not match_res:
            match_res = re.search(r'\\"garturlres\\",\\"(https?://[^\\"]+)\\"', res.text)
        if match_res:
            target = match_res.group(1)
            target = target.replace('\\u003d', '=').replace('\\u0026', '&').replace('\\/', '/').replace(r'\=', '=').replace(r'\&', '&')
            if article_content.safe_follow_url(target):
                return target
    except (crawler_runtime.CrawlCancelled, crawler_runtime.CrawlDeadline):
        raise
    except Exception:
        pass
    return url

def aggregator_public_link(response, title):
    """Find a visible publisher link only when its headline matches closely."""
    host=(urlsplit(str(response.url)).hostname or '').lower()
    if host not in ('news.google.com','bing.com','www.bing.com') or not title: return None
    soup=BeautifulSoup(response.text,'lxml')
    wanted=article_content.normalize(title).casefold()
    if len(wanted)<12: return None
    matches=[]
    for anchor in soup.select('a[href]'):
        label=article_content.normalize(anchor.get_text(' ',strip=True)).casefold()
        if len(label)<12: continue
        target=urljoin(str(response.url),anchor.get('href',''))
        target_host=(urlsplit(target).hostname or '').lower()
        if not article_content.safe_follow_url(target) or any(target_host==d or target_host.endswith('.'+d) for d in ('google.com','bing.com','microsoft.com','youtube.com','gstatic.com')):
            continue
        ratio=SequenceMatcher(None,label,wanted).ratio()
        if ratio>=.8: matches.append((ratio,target))
    return max(matches)[1] if matches else None


import atexit
import queue

class PersistentBrowserPool:
    def __init__(self, size=2):
        self.size = size
        self.pool = queue.Queue()
        # Empty slots are filled lazily, within the requesting task's deadline.
        for _ in range(size):
            self.pool.put(None)

    @staticmethod
    def _readline(proc, deadline):
        result = queue.Queue(maxsize=1)
        def read():
            try:
                result.put(proc.stdout.readline())
            except Exception:
                result.put('')
        threading.Thread(target=read, daemon=True).start()
        while True:
            context = crawler_runtime.current()
            if context:
                context.check()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('Browser worker response timed out')
            try:
                return result.get(timeout=min(0.1, remaining))
            except queue.Empty:
                continue

    def _create_worker(self, deadline):
        worker_script = os.path.join(os.path.dirname(__file__), 'public_render.py')
        proc = None
        try:
            proc = subprocess.Popen(
                [sys.executable, worker_script], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, encoding='utf-8', env={**os.environ, 'PYTHONUTF8': '1'},
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            if self._readline(proc, deadline).strip() != 'READY':
                raise RuntimeError('Browser worker failed to initialize')
            return proc
        except (crawler_runtime.CrawlCancelled, crawler_runtime.CrawlDeadline):
            self._kill_proc(proc)
            raise
        except Exception:
            self._kill_proc(proc)
            return None

    def _kill_proc(self, proc):
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=0.5)
        except Exception:
            pass
        # Close pipes after termination so outstanding reader threads can finish.
        if proc.poll() is not None:
            for stream in (proc.stdin, proc.stdout):
                if stream:
                    try:
                        stream.close()
                    except Exception:
                        pass

    def render(self, url: str, timeout_seconds: float = 8.0) -> dict | None:
        deadline = time.monotonic() + max(0, timeout_seconds)
        while True:
            context = crawler_runtime.current()
            if context:
                context.check()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            try:
                worker = self.pool.get(timeout=min(0.1, remaining))
                break
            except queue.Empty:
                continue
        reusable = False
        try:
            if worker is None or worker.poll() is not None:
                self._kill_proc(worker)
                worker = self._create_worker(deadline)
            if worker is None or time.monotonic() >= deadline:
                return None
            worker.stdin.write(url + '\n')
            worker.stdin.flush()
            line = self._readline(worker, deadline)
            data = json.loads(line)
            if not isinstance(data, dict):
                return None
            reusable = worker.poll() is None
            return data
        except (crawler_runtime.CrawlCancelled, crawler_runtime.CrawlDeadline):
            raise
        except Exception:
            return None
        finally:
            if reusable:
                self.pool.put(worker)
            else:
                self._kill_proc(worker)
                self.pool.put(None)

    def shutdown(self):
        while True:
            try:
                self._kill_proc(self.pool.get_nowait())
            except queue.Empty:
                break

_PERSISTENT_BROWSER_POOL = PersistentBrowserPool(size=2)
atexit.register(_PERSISTENT_BROWSER_POOL.shutdown)


def render_response(url, session, max_seconds=10, *, original=None):
    """Parse an already-permitted, public HTML snapshot. No external browser navigation."""
    if (not article_content.safe_follow_url(url) or original is None or original.status_code!=200
            or str(original.url)!=str(url) or len(original.content)>1500000
            or getattr(session, "_credentials_applied",False)):
        return None
    from public_pipeline import page
    result = page(original).content
    if (result.access not in ("dynamic","snippet") or result.method=="partial_paywall"
            or page(original).soup.find('input',type='password') or page(original).soup.find('form',action=re.compile('login|auth',re.I))):
        return None
    context = crawler_runtime.current()
    if context:
        context.check()
    deadline = getattr(session, "_crawler_deadline", None)
    remaining = min(max_seconds, deadline - time.monotonic() - 1) if deadline else max_seconds
    if remaining < 2:
        return None
    try:
        request = json.dumps({"url":url,"html":original.text}, ensure_ascii=False)
        data = _PERSISTENT_BROWSER_POOL.render(request, timeout_seconds=remaining)
        if not data or not data.get("html") or data.get("url")!=url:
            return None
        response = requests.Response()
        response.status_code = data.get("status", 200) or 200
        response.url = data.get("url", url)
        response._content = data["html"].encode("utf-8")
        response.encoding = "utf-8"
        response.headers["Content-Type"] = "text/html; charset=utf-8"
        response._research_browser = True
        return response
    except (crawler_runtime.CrawlCancelled, crawler_runtime.CrawlDeadline):
        raise
    except Exception:
        return None


def find_prtimes_source_url(soup) -> str | None:
    """Find corporate press release links (PR TIMES or @Press) within an article."""
    if not soup:
        return None
    for a in soup.select('a[href]'):
        href = a.get('href', '').strip()
        if re.search(r'https?://prtimes\.jp/main/html/rd/p/\d+\.\d+\.html', href, re.I):
            return href
        if re.search(r'https?://www\.atpress\.ne\.jp/news/\d+', href, re.I):
            return href
    return None


def recover_prtimes_source(session, response, fetch):
    """Recover original full press release if article links to PR TIMES or @Press."""
    try:
        soup = BeautifulSoup(response.text, 'lxml')
        pr_url = find_prtimes_source_url(soup)
        if not pr_url or not article_content.safe_follow_url(pr_url):
            return None
        pr_response = fetch(session, pr_url)
        if pr_response.status_code == 200:
            pr_content = article_content.extract_content(BeautifulSoup(pr_response.text, 'lxml'))
            if pr_content.access == 'body' and len(pr_content.text) >= 300:
                setattr(pr_response, '_original_article_url', str(response.url))
                return pr_response
    except (crawler_runtime.CrawlCancelled, crawler_runtime.CrawlDeadline):
        raise
    except Exception:
        pass
    return None


def recover_yahoo_syndicated(session, response, title: str, fetch):
    """Recover full syndicated article from Yahoo News Japan when original is paywalled or restricted."""
    if not title or len(title.strip()) < 6:
        return None
    host = (urlsplit(str(response.url)).hostname or '').lower()
    supported_hosts = (
        'nikkei.com', 'diamond.jp', 'toyokeizai.net', 'president.jp', 'itmedia.co.jp',
        'impress.co.jp', 'ascii.jp', 'newspicks.com', 'asahi.com', 'sankei.com',
        'yomiuri.co.jp', 'mainichi.jp', 'businessinsider.jp', 'news.google.com',
        'xtrend.nikkei.com', 'tsuhanshimbun.com', 'tsuhanshinbun.com', 'logi-today.com'
    )
    if not any(d in host for d in supported_hosts):
        return None

    # Clean title for Yahoo News search - strip brackets, publication suffixes, and punctuation
    clean_title = re.sub(r'\[[^\]]+\]', ' ', title)
    clean_title = re.split(r'\s+[-|—–]\s+', clean_title)[0]
    clean_title = re.sub(r'[【（(][^】）)]+[】）)]', ' ', clean_title)
    clean_title = re.sub(r'[「」『』"“”\'、。・…―—:]', ' ', clean_title)
    tokens = [w for w in re.split(r'[\s\u3000]+', clean_title) if len(w) >= 2]
    if tokens:
        search_query = ' '.join(tokens[:4])
    else:
        search_query = clean_title.strip()[:35]
    if len(search_query) < 4:
        search_query = title.strip()[:25]

    search_url = f"https://news.yahoo.co.jp/search?p={quote(search_query)}&ei=utf-8"
    try:
        s_resp = fetch(session, search_url)
        if s_resp.status_code != 200:
            return None
        soup = BeautifulSoup(s_resp.text, 'lxml')
        
        # Collect candidate article links, skipping ranking numbers
        candidate_links = []
        for a in soup.find_all('a', href=True):
            href = a.get('href', '')
            if '/articles/' in href and article_content.safe_follow_url(href):
                txt = a.get_text(' ', strip=True)
                if len(txt) > 12 and not (txt[:2].strip().isdigit() and (' ' in txt[:3] or '位' in txt[:3])):
                    candidate_links.append((txt, href))

        norm_title = re.sub(r'[\s\W_]+', '', title.lower())
        for c_txt, y_url in candidate_links[:5]:
            norm_cand = re.sub(r'[\s\W_]+', '', c_txt.lower())
            ratio = SequenceMatcher(None, clean_title.lower(), c_txt.lower()).ratio()
            has_token = any(re.sub(r'[\s\W_]+', '', tok.lower()) in norm_cand for tok in tokens if len(tok) >= 3)
            in_cand = (len(norm_title) >= 8 and norm_title[:12] in norm_cand) or (len(norm_cand) >= 8 and norm_cand[:12] in norm_title)
            if ratio >= 0.30 or has_token or in_cand:
                y_resp = fetch(session, y_url)
                if y_resp.status_code != 200:
                    continue
                y_paged = follow_pagination(y_resp, session, fetch)
                y_soup = BeautifulSoup(y_paged.text, 'lxml')
                y_content = article_content.extract_content(y_soup)
                if y_content.access == 'body' and len(y_content.text or '') >= 300:
                    setattr(y_paged, '_original_article_url', str(response.url))
                    return y_paged
    except (crawler_runtime.CrawlCancelled, crawler_runtime.CrawlDeadline):
        raise
    except Exception:
        pass
    return None
