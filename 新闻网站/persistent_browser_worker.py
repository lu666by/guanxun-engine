"""Persistent Playwright browser worker with Scrapling stealth, CDP attach, storage state, and Shadow DOM piercing."""
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8")

from playwright.sync_api import sync_playwright

_AD_AND_TRACKER_DOMAINS = (
    "doubleclick.net",
    "googlesyndication.com",
    "googletagmanager.com",
    "google-analytics.com",
    "criteo.com",
    "outbrain.com",
    "taboola.com",
    "popin.cc",
    "logly.co.jp",
    "yads.c.yimg.jp",
    "yjtag.yahoo.co.jp",
    "chartbeat.com",
    "cxense.com",
    "facebook.net",
    "connect.facebook.net",
    "analytics.twitter.com",
    "adservice.google.com",
    "scorecardresearch.com",
    "rubiconproject.com",
    "pubmatic.com",
    "openx.net",
    "amazon-adsystem.com",
    "adingo.jp",
    "microad.jp",
    "geniee.co.jp",
    "nend.net",
    "i-mobile.co.jp",
    "kau.li",
    "b.hatena.ne.jp",
    "ptengine.jp",
    "karte.io",
)

# Borrowed from Scrapling's engines/constants.py to strip automation markers and defeat WAF checks
_HARMFUL_ARGS = [
    "--enable-automation",
    "--disable-popup-blocking",
    "--disable-component-update",
    "--disable-default-apps",
    "--disable-extensions",
]

_STEALTH_LAUNCH_ARGS = [
    "--no-pings",
    "--no-first-run",
    "--disable-infobars",
    "--disable-breakpad",
    "--no-service-autorun",
    "--password-store=basic",
    "--disable-hang-monitor",
    "--no-default-browser-check",
    "--disable-session-crashed-bubble",
    "--disable-search-engine-choice-screen",
    "--test-type",
    "--mute-audio",
    "--disable-sync",
    "--hide-scrollbars",
    "--disable-logging",
    "--enable-async-dns",
    "--disable-translate",
    "--disable-voice-input",
    "--disable-wake-on-wifi",
    "--ignore-gpu-blocklist",
    "--enable-tcp-fast-open",
    "--disable-cloud-import",
    "--disable-print-preview",
    "--disable-dev-shm-usage",
    "--metrics-recording-only",
    "--disable-crash-reporter",
    "--disable-partial-raster",
    "--disable-gesture-typing",
    "--disable-checker-imaging",
    "--disable-prompt-on-repost",
    "--force-color-profile=srgb",
    "--font-render-hinting=none",
    "--aggressive-cache-discard",
    "--disable-cookie-encryption",
    "--disable-domain-reliability",
    "--disable-threaded-animation",
    "--disable-threaded-scrolling",
    "--enable-simple-cache-backend",
    "--disable-background-networking",
    "--enable-surface-synchronization",
    "--disable-image-animation-resync",
    "--disable-renderer-backgrounding",
    "--disable-ipc-flooding-protection",
    "--prerender-from-omnibox=disabled",
    "--safebrowsing-disable-auto-update",
    "--disable-offer-upload-credit-cards",
    "--disable-background-timer-throttling",
    "--disable-new-content-rendering-timeout",
    "--run-all-compositor-stages-before-draw",
    "--disable-client-side-phishing-detection",
    "--disable-backgrounding-occluded-windows",
    "--disable-layer-tree-host-memory-pressure",
    "--autoplay-policy=user-gesture-required",
    "--disable-offer-store-unmasked-wallet-cards",
    "--disable-blink-features=AutomationControlled",
    "--disable-component-extensions-with-background-pages",
    "--blink-settings=primaryHoverType=2,availableHoverTypes=2,primaryPointerType=4,availablePointerTypes=4",
    "--disable-features=AudioServiceOutOfProcess,TranslateUI,BlinkGenPropertyTrees",
]

# Borrowed from Scrapling's engines/toolbelt/convertor.py (SHADOW_SNAPSHOT_JS)
_SHADOW_SNAPSHOT_JS = r"""
() => {
    if (!Array.from(document.querySelectorAll('*')).some(node => node.shadowRoot)) return null;
    const documentCopy = document.implementation.createHTMLDocument('');
    let roots = 0;
    function copy(node, pierce = true) {
        if (node.nodeType !== Node.ELEMENT_NODE) return node.cloneNode(true);
        const name = node.prefix ? `${node.prefix}:${node.localName}` : node.localName;
        const target = documentCopy.createElementNS(node.namespaceURI, name);
        for (const attr of node.attributes) target.setAttributeNS(attr.namespaceURI, attr.name, attr.value);
        if (pierce && node instanceof HTMLSlotElement && node.getRootNode() instanceof ShadowRoot) {
            const assigned = node.assignedNodes();
            for (const child of assigned.length ? assigned : node.childNodes) target.append(copy(child));
            return target;
        }
        if (pierce && node.shadowRoot) {
            roots++;
            const shadow = documentCopy.createElement('shadow-root');
            for (const child of node.shadowRoot.childNodes) shadow.append(copy(child));
            target.append(shadow);
        } else {
            const template = node instanceof HTMLTemplateElement;
            const source = template ? node.content : node;
            const destination = template ? target.content : target;
            for (const child of source.childNodes) destination.append(copy(child, pierce && !template));
        }
        return target;
    }
    const root = copy(document.documentElement);
    if (!roots) return null;
    document.adoptNode(root);
    const doctype = document.doctype ? new XMLSerializer().serializeToString(document.doctype) : '';
    return doctype + root.outerHTML;
}
"""


def is_valid_http_url(url: str) -> bool:
    try:
        p = urlsplit(url)
        return p.scheme in ("http", "https") and bool(p.hostname) and not p.username and not p.password
    except Exception:
        return False


def _is_ad_or_tracker_host(url: str) -> bool:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except Exception:
        return False
    if not host:
        return False
    return any(host == d or host.endswith("." + d) for d in _AD_AND_TRACKER_DOMAINS)


def _load_configured_playwright_cookies(base_dir: Path) -> list[dict]:
    """Load cookies from site_credentials.json files so headless browser inherits subscriber cookies."""
    cookies_out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    cred_paths = [
        base_dir / "country_data" / "japan" / "site_credentials.json",
        base_dir / "site_credentials.json",
    ]
    for path in cred_paths:
        if not path.is_file():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(payload, dict):
            continue
        for domain, cfg in payload.items():
            if not isinstance(cfg, dict) or cfg.get("enabled") is False:
                continue
            clean_domain = str(domain or "").strip().lower()
            if not clean_domain:
                continue
            cookie_domain = clean_domain if clean_domain.startswith(".") else f".{clean_domain}"
            raw_cookies: dict[str, str] = {}
            if isinstance(cfg.get("cookies"), dict):
                for k, v in cfg["cookies"].items():
                    if str(k).strip():
                        raw_cookies[str(k).strip()] = str(v).strip()
            cookie_header = str(cfg.get("cookie_header") or "").strip()
            if cookie_header:
                for part in cookie_header.split(";"):
                    if "=" in part:
                        k, v = part.split("=", 1)
                        if k.strip():
                            raw_cookies[k.strip()] = v.strip()
            for name, value in raw_cookies.items():
                if not name or not value or (cookie_domain, name) in seen:
                    continue
                seen.add((cookie_domain, name))
                cookies_out.append(
                    {
                        "name": name,
                        "value": value,
                        "domain": cookie_domain,
                        "path": "/",
                    }
                )
    return cookies_out


def _resolve_cdp_url(base_dir: Path) -> str:
    env_cdp = os.environ.get("NEWS_CRAWLER_CDP_URL", "").strip()
    if env_cdp:
        return env_cdp
    cdp_file = base_dir / "outputs" / "browser_state" / "cdp_endpoint.txt"
    if cdp_file.is_file():
        try:
            return cdp_file.read_text(encoding="utf-8").strip()
        except Exception:
            return ""
    return ""


def _resolve_storage_state_path(base_dir: Path) -> Path | None:
    env_state = os.environ.get("NEWS_CRAWLER_STORAGE_STATE", "").strip()
    if env_state and Path(env_state).is_file():
        return Path(env_state)
    default_state = base_dir / "outputs" / "browser_state" / "storage_state.json"
    if default_state.is_file():
        return default_state
    return None


def main():
    base_dir = Path(__file__).resolve().parent
    cdp_url = _resolve_cdp_url(base_dir)
    storage_state_path = _resolve_storage_state_path(base_dir)
    configured_cookies = _load_configured_playwright_cookies(base_dir)

    with sync_playwright() as pw:
        browser = None
        context = None
        owns_context = True

        # 1. Try Scrapling RemoteSession pattern: attach to an existing logged-in browser over CDP if configured
        if cdp_url:
            try:
                browser = pw.chromium.connect_over_cdp(endpoint_url=cdp_url)
                if browser.contexts:
                    context = browser.contexts[0]
                    owns_context = False
            except Exception:
                browser = None
                context = None

        # 2. Otherwise launch stealthy local browser with Scrapling's launch flags & storage state
        if context is None:
            try:
                browser = pw.chromium.launch(
                    channel="msedge",
                    headless=True,
                    args=_STEALTH_LAUNCH_ARGS,
                    ignore_default_args=_HARMFUL_ARGS,
                )
            except Exception:
                browser = pw.chromium.launch(
                    headless=True,
                    args=_STEALTH_LAUNCH_ARGS,
                    ignore_default_args=_HARMFUL_ARGS,
                )
            ctx_kwargs = {
                "locale": "ja-JP",
                "service_workers": "block",
                "color_scheme": "dark",
                "device_scale_factor": 2,
                "ignore_https_errors": True,
                "extra_http_headers": {"Referer": "https://www.google.co.jp/"},
            }
            if storage_state_path is not None:
                ctx_kwargs["storage_state"] = str(storage_state_path)
            context = browser.new_context(**ctx_kwargs)
            context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")

        if configured_cookies:
            try:
                context.add_cookies(configured_cookies)
            except Exception:
                pass

        def route_handler(route):
            # Abort heavy binary resources and ad/tracker domains to accelerate DOM rendering
            req = route.request
            if req.resource_type in ("image", "font", "media", "stylesheet") or _is_ad_or_tracker_host(req.url):
                route.abort()
            else:
                route.continue_()

        page = context.new_page()
        page.route("**/*", route_handler)
        captured_api_jsons: list[str] = []

        def on_response(resp):
            if len(captured_api_jsons) >= 8:
                return
            try:
                if resp.status != 200:
                    return
                if resp.request.resource_type not in ("xhr", "fetch"):
                    return
                ct = (resp.headers.get("content-type") or "").lower()
                if "json" not in ct or _is_ad_or_tracker_host(resp.url):
                    return
                body_bytes = resp.body()
                if 80 <= len(body_bytes) <= 250000:
                    text = body_bytes.decode("utf-8", errors="ignore").strip()
                    if text.startswith(("{", "[")) and "</script" not in text.lower():
                        captured_api_jsons.append(text)
            except Exception:
                pass

        page.on("response", on_response)

        # Signal ready to manager
        sys.stdout.write("READY\n")
        sys.stdout.flush()

        for line in sys.stdin:
            url = line.strip()
            if not url or url == "__EXIT__":
                break
            if not is_valid_http_url(url):
                sys.stdout.write(json.dumps({"status": 0, "url": url, "html": ""}, ensure_ascii=False) + "\n")
                sys.stdout.flush()
                continue
            captured_api_jsons.clear()
            try:
                response = page.goto(url, wait_until="domcontentloaded", timeout=6000, referer="https://www.google.co.jp/")
                title_lower = (page.title() or "").lower()
                if any(k in title_lower for k in ("just a moment", "attention required", "security check", "captcha", "しばらくお待ち")):
                    page.wait_for_timeout(1000)
                else:
                    page.wait_for_timeout(200)
                final_url = page.url
                status = response.status if response else 200
                html_text = None
                try:
                    html_text = page.evaluate(_SHADOW_SNAPSHOT_JS)
                except Exception:
                    html_text = None
                if not html_text:
                    html_text = page.content()
                if captured_api_jsons:
                    injected = "".join(
                        f'<script type="application/json" class="__scrapling_captured_api__">{payload}</script>'
                        for payload in captured_api_jsons
                    )
                    if "</body>" in html_text:
                        html_text = html_text.replace("</body>", f"{injected}</body>", 1)
                    else:
                        html_text = html_text + injected
                data = {"status": status, "url": final_url, "html": html_text}
                sys.stdout.write(json.dumps(data, ensure_ascii=False) + "\n")
                sys.stdout.flush()
            except Exception as exc:
                err_data = {"status": 0, "url": url, "html": "", "error": str(exc)}
                sys.stdout.write(json.dumps(err_data, ensure_ascii=False) + "\n")
                sys.stdout.flush()

        try:
            page.close()
        except Exception:
            pass
        if owns_context:
            try:
                context.close()
            except Exception:
                pass
            try:
                if browser:
                    browser.close()
            except Exception:
                pass


if __name__ == "__main__":
    main()
