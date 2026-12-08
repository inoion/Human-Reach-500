"""Stage A live connectivity test for the ScrapeOps Proxy API.

Usage (from backend/):
    python -m scripts.test_scrapeops                 # usage check + 1 standard request (~1 credit)
    python -m scripts.test_scrapeops --url https://www.walmart.com/ --smart
                                                     # cost-aware escalation (may use 10-25 credits)

Never prints the API key.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys

from app.core.config import get_settings
from app.core.logging import setup_logging
from app.scraping.scrapeops_client import ScrapeOpsClient, ScrapeOpsError, Tier

DEFAULT_URL = "https://httpbin.org/anything?probe=humanreach"


async def main(url: str, smart: bool, max_tier: str) -> int:
    setup_logging()
    if not get_settings().scrapeops_configured:
        print("SCRAPEOPS_API_KEY is not set. Copy .env.example to .env and add your key.")
        return 2

    async with ScrapeOpsClient() as client:
        print("== 1. Account usage (authentication check)")
        try:
            usage_before = await client.get_account_usage()
            print(json.dumps(usage_before, indent=2, default=str))
        except ScrapeOpsError as exc:
            print(f"FAILED: {exc}")
            return 1

        print(f"\n== 2. Fetch {url} ({'smart escalation' if smart else 'standard tier'})")
        try:
            if smart:
                result = await client.fetch_smart(url, max_tier=Tier(max_tier))
            else:
                result = await client.fetch(url, tier=Tier.STANDARD)
        except ScrapeOpsError as exc:
            print(f"FAILED: {exc}")
            return 1
        print(json.dumps(result.summary(), indent=2))

        # For the httpbin echo, prove the request really went through the proxy.
        if "httpbin.org/anything" in url and result.html:
            try:
                echo = json.loads(result.html)
                print("\nhttpbin saw origin IP:", echo.get("origin"), "| args:", echo.get("args"))
                content_ok = echo.get("args", {}).get("probe") == "humanreach"
            except ValueError:
                content_ok = False
            print("Echo content verified:", content_ok)
        else:
            content_ok = result.ok

        print("\n== 3. Request log (redacted)")
        for r in client.request_log:
            print(f"  attempt={r.attempt} tier={r.tier} status={r.status_code} "
                  f"elapsed={r.elapsed_ms}ms est_credits={r.estimated_credits} "
                  f"reported_credits={r.reported_credits} error={r.error}")
        print(f"Credits used this run: {client.total_credits_used}")

        try:
            usage_after = await client.get_account_usage()
            before = usage_before.get("results", usage_before).get("used_api_credits")
            after = usage_after.get("results", usage_after).get("used_api_credits")
            if isinstance(before, (int, float)) and isinstance(after, (int, float)):
                print(f"Account used_api_credits: {before} -> {after} (delta {after - before}; "
                      "may lag a few seconds)")
        except ScrapeOpsError:
            pass

        passed = result.status_code == 200 and content_ok
        print("\nRESULT:", "PASS" if passed else "FAIL")
        return 0 if passed else 1


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--url", default=DEFAULT_URL)
    p.add_argument("--smart", action="store_true", help="use cost-aware tier escalation")
    p.add_argument("--max-tier", default=Tier.RESIDENTIAL_RENDER.value, choices=[t.value for t in Tier])
    a = p.parse_args()
    sys.exit(asyncio.run(main(a.url, a.smart, a.max_tier)))
