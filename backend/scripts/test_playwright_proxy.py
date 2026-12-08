"""Live test: Playwright through the ScrapeOps residential proxy port.

Reports success, number of proxied requests and the credits ScrapeOps reported
via the sops_api_credits header. Never prints the key.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time

from playwright.async_api import async_playwright

from app.chat.proxy import playwright_proxy
from app.core.logging import redact, setup_logging

BLOCK = {"image", "font", "media"}


async def main(url: str, residential: bool) -> int:
    setup_logging()
    proxy = playwright_proxy(residential=residential)
    if not proxy:
        print("FAIL: proxy not configured")
        return 1
    stats = {"requests": 0, "blocked": 0, "credits_header": 0, "responses_with_header": 0, "statuses": {}}
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, proxy=proxy)
        ctx = await browser.new_context(ignore_https_errors=True, viewport={"width": 1366, "height": 900})
        page = await ctx.new_page()

        async def route(r):
            if r.request.resource_type in BLOCK:
                stats["blocked"] += 1
                return await r.abort()
            stats["requests"] += 1
            await r.continue_()

        async def on_resp(resp):
            st = stats["statuses"]; st[resp.status] = st.get(resp.status, 0) + 1
            try:
                h = await resp.all_headers()
            except Exception:
                return
            if "sops_api_credits" in h:
                stats["responses_with_header"] += 1
                try: stats["credits_header"] += int(float(h["sops_api_credits"]))
                except ValueError: pass

        await page.route("**/*", route)
        page.on("response", lambda r: asyncio.ensure_future(on_resp(r)))
        t0 = time.monotonic()
        try:
            resp = await page.goto(url, wait_until="domcontentloaded", timeout=90_000)
            await page.wait_for_timeout(3000)
            body = (await page.inner_text("body"))[:300]
            print("status:", resp.status if resp else None, "elapsed_s:", round(time.monotonic() - t0, 1))
            print("title:", await page.title())
            print("body:", redact(body.replace("\n", " ")))
        except Exception as e:
            print("FAIL:", redact(f"{type(e).__name__}: {e}")[:400])
            await browser.close()
            return 1
        await browser.close()
    print(json.dumps(stats))
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="https://httpbin.org/anything?probe=playwright")
    ap.add_argument("--no-residential", action="store_true")
    a = ap.parse_args()
    raise SystemExit(asyncio.run(main(a.url, not a.no_residential)))
