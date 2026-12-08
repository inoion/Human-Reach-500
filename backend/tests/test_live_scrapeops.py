"""Live test against the real ScrapeOps API (~1 credit). Skipped when no key is set.

Run explicitly with:  pytest -m live
"""
import json

import pytest

from app.core.config import get_settings
from app.scraping.scrapeops_client import ScrapeOpsClient, Tier

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not get_settings().scrapeops_configured, reason="SCRAPEOPS_API_KEY not set"),
]


async def test_live_auth_and_standard_fetch():
    async with ScrapeOpsClient() as c:
        usage = await c.get_account_usage()
        assert "used_api_credits" in usage or usage  # auth works
        r = await c.fetch("https://httpbin.org/anything?probe=humanreach", tier=Tier.STANDARD)
    assert r.status_code == 200
    assert json.loads(r.html)["args"]["probe"] == "humanreach"
