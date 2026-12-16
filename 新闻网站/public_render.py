"""Render scripts in an already permitted public HTML snapshot only.

This worker has no login state. Contexts are destroyed after each document.
The document and inline scripts can run, but external resources, API calls,
web sockets, downloads, forms and navigation are not enabled.
"""
from __future__ import annotations

import json
import os
import sys
from urllib.parse import urlsplit

POLICY = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
          "img-src data:; connect-src 'none'; form-action 'none'; base-uri 'none'; "
          "frame-src 'none'; object-src 'none'; worker-src 'none'")


def render(browser, job):
    markup = job.get("html")
    url = job.get("url") or ""
    if (not isinstance(markup,str) or not markup or len(markup)>1500000
            or urlsplit(url).scheme not in ("https","http")):
        return {}
    context = browser.new_context(offline=True,service_workers="block",accept_downloads=False,
                                  user_agent="InsightResearch/1.0 (public news research)")
    try:
        sent=False
        def intercept(route):
            nonlocal sent
            if not sent and route.request.resource_type=="document" and route.request.method=="GET":
                sent=True
                route.fulfill(status=200,headers={"Content-Security-Policy":POLICY},
                              content_type="text/html; charset=utf-8",body=markup)
            else:
                route.abort()
        context.route("**/*",intercept)
        page=context.new_page()
        page.on("dialog",lambda d: d.dismiss())
        page.goto("https://snapshot.invalid/",wait_until="domcontentloaded",timeout=2500)
        page.wait_for_timeout(250)
        if not sent or page.url!="https://snapshot.invalid/":
            return {}
        # Only use rendered DOM. Exclude hidden nodes, scripts and inline state.
        html=page.evaluate("""() => {
          const nodes = Array.from(document.querySelectorAll('body *')).slice(0,25000);
          for (const n of nodes) {
            if (!n.isConnected) continue;
            const style = getComputedStyle(n);
            if (n.matches('script,iframe,embed,form,object,[hidden],[aria-hidden="true"]') ||
                style.display==='none' || style.visibility==='hidden' || style.opacity==='0') n.remove();
          }
          document.querySelectorAll('script,style,noscript,base').forEach(n=>n.remove());
          return document.documentElement.outerHTML.slice(0,1500000);
        }""")
        return {"status":200,"url":url,"html":html}
    finally:
        context.close()


def serve():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as api:
        browser=api.chromium.launch(headless=True,chromium_sandbox=True,
                                    executable_path=os.environ.get("INSIGHT_BROWSER_EXE") or None)
        try:
            print("READY",flush=True)
            for raw in sys.stdin:
                try:
                    result=render(browser,json.loads(raw))
                except Exception:
                    result={}
                print(json.dumps(result,ensure_ascii=False),flush=True)
        finally:
            browser.close()


if __name__=="__main__":
    serve()
