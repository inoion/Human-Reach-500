import json
import logging
from urllib.parse import parse_qs, unquote, urlsplit

import httpx
import pytest

from app.core.logging import RedactingFilter, redact
from app.scraping.content import ContentQuality
from app.scraping.scrapeops_client import (
    ScrapeOpsAuthError, ScrapeOpsBadRequest, ScrapeOpsClient, ScrapeOpsConfigError,
    ScrapeOpsCreditsExhausted, Tier, build_js_scenario, estimate_credits,
)
from tests.conftest import FAKE_KEY, real_page


def make_client(settings, handler, no_sleep):
    return ScrapeOpsClient(settings, transport=httpx.MockTransport(handler), sleep=no_sleep)


def qs(request: httpx.Request) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(str(request.url)).query).items()}


# ------------------------------------------------------------------ request building
async def test_standard_request_params(settings, no_sleep):
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(200, text=real_page())

    async with make_client(settings, handler, no_sleep) as c:
        r = await c.fetch("https://www.example.com/help?a=1&b=2", tier=Tier.STANDARD)

    q = qs(seen[0])
    assert str(seen[0].url).startswith("https://proxy.scrapeops.io/v1/?")
    assert q["api_key"] == FAKE_KEY
    assert q["url"] == "https://www.example.com/help?a=1&b=2"   # target survives encoding intact
    assert "a=1" not in str(seen[0].url).split("url=")[0]        # not leaked as API params
    assert q["country"] == "us"
    assert "render_js" not in q and "residential" not in q
    assert r.ok and r.estimated_credits == 1


async def test_render_and_residential_flags_lowercase(settings, no_sleep):
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(200, text=real_page())

    async with make_client(settings, handler, no_sleep) as c:
        r = await c.fetch("https://x.com", render_js=True, residential=True)
    q = qs(seen[0])
    assert q["render_js"] == "true" and q["residential"] == "true"
    assert r.estimated_credits == 25


async def test_js_scenario_encoded_and_implies_render(settings, no_sleep):
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(200, text=real_page())

    steps = [{"wait": 1000}, {"scroll_y": 800}, {"wait_for_and_click": "#chat button"}]
    async with make_client(settings, handler, no_sleep) as c:
        await c.fetch("https://x.com", js_scenario=steps)
    raw = str(seen[0].url)
    assert "js_scenario=%7B%22instructions%22" in raw          # URL-encoded JSON, not base64
    q = qs(seen[0])
    assert json.loads(q["js_scenario"]) == {"instructions": steps}
    assert q["render_js"] == "true"


def test_js_scenario_validation():
    assert json.loads(build_js_scenario([{"fill": ["#q", "hello"]}]))["instructions"][0]["fill"] == ["#q", "hello"]
    for bad in ([], [{"hover": "#x"}], [{"wait": "1000"}], [{"wait": True}],
                [{"fill": ["#only-selector"]}], [{"wait": 1, "click": "#a"}]):
        with pytest.raises(ValueError):
            build_js_scenario(bad)


def test_credit_estimates():
    assert estimate_credits(False, False) == 1
    assert estimate_credits(True, False) == 10
    assert estimate_credits(False, True) == 10
    assert estimate_credits(True, True) == 25


# ------------------------------------------------------------------ status handling
async def test_retries_500_then_succeeds(settings, no_sleep):
    responses = iter([httpx.Response(500, text="fail"), httpx.Response(429, text="busy"),
                      httpx.Response(200, text=real_page())])
    async with make_client(settings, lambda req: next(responses), no_sleep) as c:
        r = await c.fetch("https://x.com")
    assert r.ok and r.attempts == 3
    assert no_sleep.calls[0] < no_sleep.calls[1]                # exponential backoff
    assert [l.estimated_credits for l in c.request_log] == [0, 0, 1]  # 500/429 not billed


async def test_retries_exhausted_returns_failure(settings, no_sleep):
    async with make_client(settings, lambda req: httpx.Response(500, text="nope"), no_sleep) as c:
        r = await c.fetch("https://x.com")
    assert not r.ok and r.html is None and r.attempts == 2 and "500" in r.error   # a 500 is retried once


async def test_timeout_is_retried(settings, no_sleep):
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ReadTimeout("slow", request=req)
        return httpx.Response(200, text=real_page())

    async with make_client(settings, handler, no_sleep) as c:
        r = await c.fetch("https://x.com")
    assert r.ok and r.attempts == 2


@pytest.mark.parametrize("status,exc", [(403, ScrapeOpsAuthError), (401, ScrapeOpsCreditsExhausted),
                                        (400, ScrapeOpsBadRequest)])
async def test_non_retryable_errors_raise(settings, no_sleep, status, exc):
    calls = []

    def handler(req):
        calls.append(req)
        return httpx.Response(status, text=f"error mentioning {FAKE_KEY}")

    async with make_client(settings, handler, no_sleep) as c:
        with pytest.raises(exc) as info:
            await c.fetch("https://x.com")
    assert len(calls) == 1
    assert FAKE_KEY not in str(info.value)


async def test_200_block_page_is_not_success(settings, no_sleep):
    block = "<html><title>Access Denied</title><body>Access Denied" + "<p>x</p>" * 50 + "</body></html>"
    async with make_client(settings, lambda req: httpx.Response(200, text=block), no_sleep) as c:
        r = await c.fetch("https://x.com")
    assert r.status_code == 200 and not r.ok
    assert r.assessment.quality is ContentQuality.BLOCKED


async def test_missing_key_raises(settings, no_sleep):
    settings.scrapeops_api_key = settings.scrapeops_api_key.__class__("")
    async with make_client(settings, lambda req: httpx.Response(200), no_sleep) as c:
        with pytest.raises(ScrapeOpsConfigError):
            await c.fetch("https://x.com")


# ------------------------------------------------------------------ escalation
async def test_smart_escalates_js_shell_to_render_only(settings, no_sleep):
    shell = "<html><head><title>x</title></head><body><div id=\"root\"></div>" + " " * 300 + "</body></html>"

    def handler(req):
        return httpx.Response(200, text=real_page() if qs(req).get("render_js") == "true" else shell)

    async with make_client(settings, handler, no_sleep) as c:
        r = await c.fetch_smart("https://spa.example.com/help")
        assert r.ok and r.tiers_tried == ["standard", "render"]
        assert r.estimated_credits == 11
        # Next page on the same domain starts at the tier that worked.
        r2 = await c.fetch_smart("https://spa.example.com/contact")
        assert r2.tiers_tried == ["render"]


async def test_smart_does_not_escalate_a_block_page(settings, no_sleep):
    """Cost/access policy: a bot-protection page is recorded, never retried via residential or rendering."""
    block = "<html><title>Access Denied</title><body>Access Denied" + "<p>x</p>" * 50 + "</body></html>"
    seen = []

    def handler(req):
        seen.append(qs(req))
        return httpx.Response(200, text=real_page() if qs(req).get("residential") == "true" else block)

    async with make_client(settings, handler, no_sleep) as c:
        r = await c.fetch_smart("https://blocky.example.com/")
    assert not r.ok and r.tiers_tried == ["standard"] and len(seen) == 1
    assert r.assessment.quality.value == "blocked"


async def test_residential_disabled_is_respected(settings, no_sleep):
    settings.scrapeops_residential = False
    seen = []
    block = "<html><title>Access Denied</title><body>Access Denied" + "<p>x</p>" * 50 + "</body></html>"

    def handler(req):
        seen.append(qs(req))
        return httpx.Response(200, text=block)

    async with make_client(settings, handler, no_sleep) as c:
        r = await c.fetch_smart("https://blocky.example.com/")
    assert not r.ok
    assert all("residential" not in q for q in seen)


async def test_smart_max_tier_caps_cost(settings, no_sleep):
    shell = "<html><body><div id=\"root\"></div>" + " " * 300 + "</body></html>"
    async with make_client(settings, lambda req: httpx.Response(200, text=shell), no_sleep) as c:
        r = await c.fetch_smart("https://spa.example.com/", max_tier=Tier.STANDARD)
    assert r.tiers_tried == ["standard"] and not r.ok


# ------------------------------------------------------------------ secrecy
async def test_api_key_never_in_request_log_or_summary(settings, no_sleep):
    async with make_client(settings, lambda req: httpx.Response(500, text="x"), no_sleep) as c:
        r = await c.fetch("https://x.com")
        dump = json.dumps([l.__dict__ for l in c.request_log]) + json.dumps(r.summary())
    assert FAKE_KEY not in dump


def test_redaction_of_logs(caplog):
    from app.core.logging import register_secret
    register_secret(FAKE_KEY)
    assert FAKE_KEY not in redact(f"GET https://proxy.scrapeops.io/v1/?api_key={FAKE_KEY}&url=x")
    assert "api_key=***REDACTED***" in redact("api_key=someotherkey&url=y")
    assert FAKE_KEY not in redact(f"http://scrapeops.residential=true:{FAKE_KEY}@proxy.scrapeops.io:5353")

    logger = logging.getLogger("redaction-test")
    logger.addFilter(RedactingFilter())
    with caplog.at_level(logging.INFO):
        logger.info("calling %s", f"https://proxy.scrapeops.io/v1/?api_key={FAKE_KEY}")
    assert FAKE_KEY not in caplog.text


def test_settings_repr_hides_key(settings):
    assert FAKE_KEY not in repr(settings) and FAKE_KEY not in str(settings.model_dump())


async def test_usage_endpoint(settings, no_sleep):
    def handler(req):
        assert req.url.host == "backend.scrapeops.io"
        return httpx.Response(200, json={"plan_api_credits": 1000, "used_api_credits": 5,
                                         "api_key": FAKE_KEY})
    async with make_client(settings, handler, no_sleep) as c:
        u = await c.get_account_usage()
    assert u["used_api_credits"] == 5 and "api_key" not in u


# ------------------------------------------------------------------ reported credits
async def test_reported_credits_header_used(settings, no_sleep):
    resp = lambda req: httpx.Response(200, text=real_page(), headers={"sops_api_credits": "10"})
    async with make_client(settings, resp, no_sleep) as c:
        r = await c.fetch("https://x.com")
    assert r.estimated_credits == 1 and r.reported_credits == 10 and r.credits_used == 10
    assert c.total_credits_used == 10


async def test_smart_sums_reported_credits(settings, no_sleep):
    shell = "<html><body><div id=\"root\"></div>" + " " * 300 + "</body></html>"

    def handler(req):
        if qs(req).get("render_js") == "true":
            return httpx.Response(200, text=real_page(), headers={"sops_api_credits": "10"})
        return httpx.Response(200, text=shell, headers={"sops_api_credits": "1"})

    async with make_client(settings, handler, no_sleep) as c:
        r = await c.fetch_smart("https://spa.example.com/")
    assert r.reported_credits == 11 and r.credits_used == 11


async def test_missing_header_falls_back_to_estimate(settings, no_sleep):
    async with make_client(settings, lambda req: httpx.Response(200, text=real_page()), no_sleep) as c:
        r = await c.fetch("https://x.com", render_js=True)
    assert r.reported_credits is None and r.credits_used == 10
