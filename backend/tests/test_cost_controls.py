"""Phase 2 cost optimization: credit budgets, request-type logging, cheapest-first tiers, access stops,
saved-HTML reuse and the JS Scenario fallback rule. All offline (mock transports, no credits)."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlalchemy import select

from app import pipeline
from app.core.memory import MemoryGuard
from app.crawler.engine import BLOCKED_HOST_SKIP, BrandCrawler
from app.db.models import Brand, CrawlJob
from app.db.session import SessionLocal
from app.research import STATUSES, progress, research_status, verify_integrity
from app.scraping.content import ContentQuality
from app.scraping.scrapeops_client import (CreditBudgetExceeded, CreditMeter, ScrapeOpsClient, Tier, brand_meter,
                                           request_type)
from tests.conftest import real_page


def qs(req: httpx.Request) -> dict:
    return {k: v[0] for k, v in parse_qs(urlsplit(str(req.url)).query).items()}


def client(settings, handler, no_sleep):
    return ScrapeOpsClient(settings, transport=httpx.MockTransport(handler), sleep=no_sleep)


BLOCK = "<html><title>Access Denied</title><body>Access Denied" + "<p>x</p>" * 50 + "</body></html>"
CAPTCHA = "<html><body><div id='px-captcha'>captcha</div></body></html>"


# ------------------------------------------------------------------ tier policy
def test_tier_policy_never_escalates_blocks_and_renders_only_js_shells():
    allowed = [Tier.STANDARD, Tier.RENDER, Tier.RESIDENTIAL, Tier.RESIDENTIAL_RENDER]
    nt = ScrapeOpsClient.next_tier
    assert nt(Tier.STANDARD, ContentQuality.BLOCKED, allowed) is None          # CAPTCHA: stop
    assert nt(Tier.STANDARD, ContentQuality.JS_REQUIRED, allowed) is Tier.RENDER
    assert nt(Tier.RENDER, ContentQuality.JS_REQUIRED, allowed) is None        # no residential+render
    assert nt(Tier.STANDARD, ContentQuality.OK, allowed) is None
    # outright failure: residential only if enabled, never through every tier
    assert nt(Tier.STANDARD, None, [Tier.STANDARD, Tier.RENDER]) is None
    assert nt(Tier.STANDARD, None, allowed) is Tier.RESIDENTIAL


async def test_500_is_retried_at_most_once(settings, no_sleep):
    settings.scrapeops_max_retries = 3
    n = []

    def handler(req):
        n.append(1)
        return httpx.Response(500, text="gave up")

    async with client(settings, handler, no_sleep) as c:
        r = await c.fetch("https://x.example.com/")
    assert not r.ok and len(n) == 2 and r.estimated_credits == 0


# ------------------------------------------------------------------ budgets
async def test_brand_budget_refuses_before_sending(settings, no_sleep):
    sent = []

    def handler(req):
        sent.append(qs(req)["url"])
        return httpx.Response(200, text=real_page(), headers={"sops_api_credits": "1"})

    meter = CreditMeter("b#job1", limit=3)
    tok = brand_meter.set(meter)
    try:
        async with client(settings, handler, no_sleep) as c:
            for i in range(3):
                await c.fetch(f"https://x.example.com/{i}")
            with pytest.raises(CreditBudgetExceeded):
                await c.fetch("https://x.example.com/3")
            with pytest.raises(CreditBudgetExceeded):        # a 10-credit render never fits in 0 left
                await c.fetch("https://x.example.com/r", render_js=True)
    finally:
        brand_meter.reset(tok)
    assert len(sent) == 3 and meter.spent == 3 and meter.refused == 2
    assert meter.by_type == {"page:standard": 3}


async def test_premium_domain_price_is_learned(settings, no_sleep):
    """Google-style domains bill ~10 credits per *standard* request; the budget check must know."""
    def handler(req):
        return httpx.Response(200, text=real_page(), headers={"sops_api_credits": "10"})

    meter = CreditMeter("g#job1", limit=15)
    tok = brand_meter.set(meter)
    try:
        async with client(settings, handler, no_sleep) as c:
            await c.fetch("https://help.premium.example/")
            assert c.domain_price["help.premium.example"] == 10
            with pytest.raises(CreditBudgetExceeded):
                await c.fetch("https://help.premium.example/next")   # needs ~10, only 5 left
    finally:
        brand_meter.reset(tok)
    assert meter.spent == 10


async def test_request_types_and_incremental_credit_log(settings, no_sleep, tmp_path):
    def handler(req):
        return httpx.Response(200, text=real_page(), headers={"sops_api_credits": "1" if "render_js" not in qs(req) else "10"})

    meter = CreditMeter("t#job9", limit=None)
    tok = brand_meter.set(meter)
    try:
        async with client(settings, handler, no_sleep) as c:
            c.credit_log_path = tmp_path / "c.jsonl"
            await c.fetch("https://t.example.com/robots.txt", purpose="robots")
            await c.fetch("https://t.example.com/a")
            await c.fetch("https://t.example.com/b", purpose="chat_page")
            await c.fetch("https://t.example.com/c", js_scenario=[{"wait": 10}], purpose="chat_js_scenario")
            await c.fetch("https://t.example.com/", js_scenario=[{"wait": 10}], purpose="page_render_scroll")
    finally:
        brand_meter.reset(tok)
    assert meter.by_type == {"robots:standard": 1, "page:standard": 1, "chat_page:standard": 1,
                             "chat_js_scenario:render": 10, "page_render_scroll:render": 10}
    rows = [json.loads(l) for l in (tmp_path / "c.jsonl").read_text().splitlines()]
    assert [r["type"] for r in rows] == list(meter.by_type) and all(r["brand"] == "t#job9" for r in rows)
    assert "api_key" not in (tmp_path / "c.jsonl").read_text()
    assert request_type("page", True, True) == "page:residential_render"


async def test_batch_admission_uses_estimates_and_defers_when_exhausted(settings, no_sleep):
    def handler(req):
        return httpx.Response(200, text=real_page(), headers={"sops_api_credits": "1"})

    async with client(settings, handler, no_sleep) as c:
        g = pipeline.BatchControl(MemoryGuard(1, probe=lambda: 10_000), client=c, per_brand=30, per_batch=100,
                                  credits_before=20, estimate=15)
        assert c.batch_meter is g.batch_meter and g.batch_spent() == 20
        assert g.can_start() and g.affordable()            # 20 + 15 <= 100
        running = [CreditMeter(f"r{i}", 30) for i in range(5)]
        for m in running:
            g.start(m)                                     # 20 + 5*15 + 15 > 100: wait, do not defer
        assert not g.affordable() and g.can_start() and g.budget_reason is None
        running[0].spent = 15                              # a brand that already spent its estimate
        g.batch_meter.spent += 15                          #   commits nothing more than it spent
        assert g.committed() == 20 + 15 + 4 * 15
        for m in running:
            g.finish(m)
        g.batch_meter.spent = 90                           # nothing running and 90 + 15 > 100: defer
        assert not g.can_start() and "deferred" in g.budget_reason
        assert g.ok() and g.stop_reason is None            # the budget never stops the auto-runner


async def test_batch_meter_is_a_hard_cap_for_parallel_requests(settings, no_sleep):
    """Many brands requesting at once: the batch total never exceeds the batch budget."""
    sent = []

    async def handler(req):
        sent.append(1)
        await asyncio.sleep(0.01)
        return httpx.Response(200, text=real_page(), headers={"sops_api_credits": "1"})

    async with ScrapeOpsClient(settings, transport=httpx.MockTransport(handler), sleep=no_sleep) as c:
        g = pipeline.BatchControl(MemoryGuard(1, probe=lambda: 10_000), client=c, per_brand=30, per_batch=12)

        async def brand(i):
            brand_meter.set(CreditMeter(f"b{i}#job{i}", 30))
            out = 0
            for k in range(5):
                try:
                    await c.fetch(f"https://h{i}.example.com/{k}")
                except CreditBudgetExceeded as exc:
                    assert str(exc).startswith("credit budget reached: batch")
                    out += 1
            return out

        refused = await asyncio.gather(*(brand(i) for i in range(6)))
    assert len(sent) == 12 and g.batch_spent() == 12 and sum(refused) == 30 - 12
    assert g.batch_meter.reserved == 0


def test_adaptive_brand_gate_grows_and_shrinks():
    from app.scraping.limits import AdaptiveBrandGate
    t = [0.0]
    free = [5000]
    rate = [0.0]
    g = AdaptiveBrandGate(20, 30, 4, reduce_below_mb=1500, probe=lambda: free[0], failure_rate=lambda: rate[0],
                          interval=10, clock=lambda: t[0])
    g.active = 20
    g.adapt()
    assert g.limit == 20                                   # too soon after the last change
    for _ in range(10):
        t[0] += 10
        g.active = g.limit
        g.adapt()
    assert g.limit == 30 and g.peak_limit == 30            # grows to the ceiling, never beyond
    free[0] = 1200; t[0] += 10
    g.adapt()
    assert g.limit == 22 and g.min_free_mb == 1200         # below 1.5 GB: cut by a quarter
    free[0] = 5000; rate[0] = 0.5; t[0] += 10
    g.adapt()
    assert g.limit == 20                                   # many failed requests: step down
    g.active = 3; rate[0] = 0.0; t[0] += 10
    g.adapt()
    assert g.limit == 20                                   # idle slots: no growth


async def test_gate_limits_parallel_brands():
    from app.scraping.limits import AdaptiveBrandGate
    g = AdaptiveBrandGate(3, 3, 1, probe=lambda: 5000)
    live, peak = [0], [0]

    async def work():
        async with g:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
            await asyncio.sleep(0.02)
            live[0] -= 1
    await asyncio.gather(*(work() for _ in range(10)))
    assert peak[0] == 3 and g.peak_active == 3 and g.active == 0


def test_client_pool_and_limiter_allow_full_plan_concurrency(settings):
    settings.scrapeops_concurrency_start = settings.scrapeops_concurrency_max = 200
    c = ScrapeOpsClient(settings)
    try:
        assert c.limiter.limit == 200
        pool = c._client._transport._pool
        assert pool._max_connections >= 200
    finally:
        asyncio.run(c.aclose())


async def test_repeated_scrapeops_errors_trip_the_batch(settings, no_sleep):
    settings.scrapeops_max_retries = 0

    def handler(req):
        return httpx.Response(502, text="bad gateway")

    async with client(settings, handler, no_sleep) as c:
        g = pipeline.BatchControl(MemoryGuard(1, probe=lambda: 10_000), client=c, max_request_errors=3)
        for i in range(3):
            await c.fetch(f"https://e.example.com/{i}")
        assert not g.ok() and "consecutive ScrapeOps request errors" in g.tripped_reason


# ------------------------------------------------------------------ crawler access stops
def _brand():
    return Brand(id=1, name="Ex", industry="Test", website="https://www.ex.com/", domain="ex.com",
                 homepage_url="https://www.ex.com/")


async def test_captcha_homepage_stops_brand_and_blocked_host_not_retried(settings, no_sleep, tmp_path, monkeypatch):
    monkeypatch.setattr("app.crawler.engine.EVIDENCE_DIR", tmp_path)
    monkeypatch.setattr("app.crawler.engine.PROJECT_ROOT", tmp_path)
    sent = []

    def handler(req):
        u = qs(req)["url"]
        sent.append(u)
        if u.endswith("robots.txt"):
            return httpx.Response(404, text="")
        return httpx.Response(200, text=CAPTCHA)

    async with client(settings, handler, no_sleep) as c:
        cr = BrandCrawler(c, _brand(), 1, settings)
        pages = await cr.run()
    assert "CAPTCHA" in cr.stop_reason and len(pages) == 1
    assert [u for u in sent if not u.endswith("robots.txt")] == ["https://www.ex.com/"]   # one try, no escalation

    # a blocked help host is not requested again for its other pages
    async with client(settings, handler, no_sleep) as c:
        cr = BrandCrawler(c, _brand(), 2, settings)
        cr.blocked_hosts.add("help.ex.com")
        from app.crawler.engine import PageRecord
        rec = await cr.visit(PageRecord("https://help.ex.com/s/article", 2, None, None, "link"))
    assert rec.skip_reason == BLOCKED_HOST_SKIP and rec.result is None


async def test_robots_is_fetched_directly_without_credits(settings, no_sleep, tmp_path, monkeypatch):
    monkeypatch.setattr("app.crawler.engine.EVIDENCE_DIR", tmp_path)
    settings.robots_direct = True

    async def direct(url, timeout=15.0):
        return 200, "User-agent: *\nDisallow: /"

    monkeypatch.setattr("app.crawler.engine.fetch_robots_direct", direct)

    def handler(req):
        raise AssertionError("no ScrapeOps request expected")

    async with client(settings, handler, no_sleep) as c:
        cr = BrandCrawler(c, _brand(), 3, settings)
        await cr.run()
        assert c.total_credits_used == 0 and not c.request_log
    assert "fetched directly (no credits)" in cr.robots_note and cr.stop_reason


async def test_brand_budget_stops_crawl_gracefully(settings, no_sleep, tmp_path, monkeypatch):
    monkeypatch.setattr("app.crawler.engine.EVIDENCE_DIR", tmp_path)
    monkeypatch.setattr("app.crawler.engine.PROJECT_ROOT", tmp_path)
    links = "".join(f'<a href="/help/contact-{i}">Contact customer service {i}</a>' for i in range(8))

    def handler(req):
        u = qs(req)["url"]
        if u.endswith("robots.txt"):
            return httpx.Response(404, text="")
        return httpx.Response(200, text=real_page(links), headers={"sops_api_credits": "1"})

    tok = brand_meter.set(CreditMeter("ex#job4", limit=3))
    try:
        async with client(settings, handler, no_sleep) as c:
            cr = BrandCrawler(c, _brand(), 4, settings)
            pages = await cr.run()
            assert c.total_credits_used <= 3
    finally:
        brand_meter.reset(tok)
    assert cr.budget_hit is not None
    assert sum(1 for p in pages if p.ok) == 2          # robots(1) + homepage + 1 page = 3 credits
    assert any((p.skip_reason or "").startswith("credit budget reached") for p in pages)


# ------------------------------------------------------------------ chat: JS Scenario only as fallback
def _r(status, url="https://a/1", method="playwright", reason=None):
    return SimpleNamespace(status=status, page_url=url, method=method, failure_reason=reason)


def test_js_fallback_rule():
    t = [("https://a/1", 1), ("https://a/2", 1)]
    f = pipeline.js_fallback_target
    assert f([_r("failed")], True, t) == t[0]                       # Playwright errored -> fallback
    assert f([_r("failed"), _r("no_chat_detected", "https://a/2")], True, t) == t[0]   # Delta-type case
    assert f([_r("opened")], True, t) is None                       # answer already found (Ford, Duke)
    assert f([_r("no_chat_detected")], True, t) is None             # conclusive, no paid re-check
    assert f([_r("blocked")], True, t) is None                      # CAPTCHA: never retried
    assert f([_r("failed"), _r("blocked", "https://a/2")], True, t) is None
    assert f([_r("auth_required")], True, t) is None
    assert f([_r("failed", reason="credit budget reached")], True, t) is None
    assert f([], False, t) == t[0]                                  # Playwright unavailable
    assert f([], True, []) is None


def test_chat_stage_blocked_stops_without_retry_or_js(monkeypatch, tmp_path):
    """Playwright hits a CAPTCHA on page 1 -> no second page, no residential retry, no JS Scenario."""
    calls = {"pw": [], "js": 0}

    class FakePW:
        available = True

        async def interact(self, url, depth, out_dir, tag, **kw):
            calls["pw"].append((url, kw.get("saved_html") is not None))
            from app.chat.engine import ChatResult
            return ChatResult(page_url=url, method="playwright", status="blocked", failure_reason="captcha")

    async def no_js(*a, **k):
        calls["js"] += 1

    monkeypatch.setattr(pipeline, "run_js_scenario", no_js)
    monkeypatch.setattr(pipeline, "persist_chat", lambda *a, **k: None)
    monkeypatch.setattr(pipeline, "ok_pages_for_chat",
                        lambda db, jid, n: [SimpleNamespace(url="https://a/1", depth=1),
                                            SimpleNamespace(url="https://a/2", depth=1)])
    monkeypatch.setattr(pipeline, "_saved_html", lambda db, jid: {})
    job_id = 10**9                                    # no rows exist for it: prior attempts = []
    asyncio.run(pipeline._chat_stage(None, FakePW(), job_id, tmp_path, "a", MemoryGuard(1, probe=lambda: 10_000)))
    assert calls == {"pw": [("https://a/1", True)], "js": 0}


# ------------------------------------------------------------------ statuses, progress, integrity
def test_access_stops_are_blocked_not_failed():
    j = CrawlJob(status="partial", page_crawl_status="failed", pages_crawled=0, interaction_status="not_attempted",
                 limitations=[{"type": "robots", "detail": "robots.txt disallows https://x/"}])
    assert research_status(j, True) == "blocked"
    j.limitations = [{"type": "captcha", "detail": "bot-protection page"}]
    assert research_status(j, True) == "blocked"
    j.limitations = [{"type": "credit_budget", "detail": "budget"}]
    assert research_status(j, True) == "partial"                 # a budget stop is never "completed"
    f = CrawlJob(status="partial", page_crawl_status="failed")
    pipeline._final_status(f, None, access_stop=True)
    assert f.status == "partial"
    f = CrawlJob(status="partial", page_crawl_status="failed")
    pipeline._final_status(f, None)
    assert f.status == "failed"
    c = CrawlJob(page_crawl_status="completed", interaction_status="not_attempted")
    pipeline._final_status(c, None, chat=True)
    assert c.status == "partial"                                 # chat skipped -> not completed


def test_progress_reports_credits_by_status_and_budget():
    with SessionLocal() as db:
        p = progress(db)
        assert not verify_integrity(db)
    assert set(p["credits_by_status"]) == {"completed", "partial", "blocked", "failed", "interrupted"}
    assert sum(p["credits_by_status"].values()) <= p["credits_used_total"]
    assert p["budget"]["per_brand"] > 0 and p["budget"]["per_batch"] >= p["budget"]["per_brand"]
    assert p["phase2_credits"] <= p["credits_used_total"]
    assert sum(p[s] for s in STATUSES) == p["master_list_brands"] == 500


def test_original_20_researched_brands_unchanged():
    """Snapshot of the 20 brands researched before the cost optimization (Phase 1 + batch 1)."""
    expected = {"completed": 13, "partial": 2, "blocked": 5}
    with SessionLocal() as db:
        jobs = {}
        for j in db.scalars(select(CrawlJob).order_by(CrawlJob.id)):
            jobs[j.brand_id] = j
        old = [j for j in jobs.values() if j.id <= 102]
        from app.research import has_v2
        got = {}
        for j in old:
            s = research_status(j, has_v2(db, j))
            got[s] = got.get(s, 0) + 1
    assert len(old) == 20 and got == expected
