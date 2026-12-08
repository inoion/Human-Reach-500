"""Recovery features: memory guard, browser-session cap, HTML release, and resuming interrupted jobs.

DB tests run inside an outer transaction that is rolled back, so real crawl data is never touched.
"""
import asyncio

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

import app.pipeline as pipeline
from app.chat.engine import ChatResult, PlaywrightChat
from app.core.memory import MemoryGuard, available_memory_mb
from app.db.models import Brand, ChatInteraction, CrawledPage, CrawlJob
from app.db.session import check_db, engine

INTERRUPTED = "interrupted: crawl process stopped (system low on memory) after page crawl, before chat interaction"


# ---------------------------------------------------------------- memory guard
def test_memory_guard_trips_and_stays_tripped():
    readings = iter([5000, 300, 5000])
    g = MemoryGuard(800, probe=lambda: next(readings))
    assert g.ok() is True
    assert g.ok() is False and "300 MB" in g.tripped_reason
    assert g.ok() is False  # stays stopped even if memory recovers


def test_memory_guard_unknown_memory_does_not_block():
    assert MemoryGuard(800, probe=lambda: None).ok() is True


def test_available_memory_is_measurable():
    mb = available_memory_mb()
    assert mb is None or mb > 0


# ---------------------------------------------------------------- browser cap / html release
def test_browser_sessions_capped_at_eight(settings):
    settings.playwright_max_sessions = 12
    assert PlaywrightChat(settings).max_parallel == 8
    settings.playwright_max_sessions = 1
    assert PlaywrightChat(settings).max_parallel == 1


def test_release_drops_html():
    from app.crawler.engine import BrandCrawler, PageRecord
    from app.scraping.scrapeops_client import FetchResult

    c = BrandCrawler.__new__(BrandCrawler)
    rec = PageRecord(url="https://x.example/", depth=0, parent=None, link_text=None, via="homepage")
    rec.result = FetchResult(url=rec.url, status_code=200, html="<html>big</html>", tier=None, render_js=False,
                             residential=False, assessment=None, attempts=1, elapsed_ms=0, estimated_credits=1)
    rec.links = ["x"]
    c.pages = [rec]
    c.release()
    assert rec.result.html is None and rec.links == []


# ---------------------------------------------------------------- resume (DB)
db_required = pytest.mark.skipif(not check_db()[0], reason="PostgreSQL not reachable")


@pytest.fixture
def rollback_db(monkeypatch):
    conn = engine.connect()
    trans = conn.begin()
    factory = sessionmaker(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)
    monkeypatch.setattr(pipeline, "SessionLocal", factory)
    try:
        yield factory
    finally:
        trans.rollback()
        conn.close()


def _brand(db, n):
    b = Brand(name=f"__resume_test_{n}__", industry="Test", website=f"https://r{n}.example",
              domain=f"r{n}.example", homepage_url=f"https://r{n}.example/")
    db.add(b)
    db.flush()
    return b


def _page(db, job, path, ptype="contact", depth=1):
    url = f"https://{job.brand.domain}{path}"
    db.add(CrawledPage(crawl_job_id=job.id, url=url, normalized_url=url, page_type=ptype, depth=depth,
                       http_status=200, content_quality="ok", credits_used=1))
    return url


@db_required
def test_resumable_jobs_only_interrupted_latest(rollback_db):
    with rollback_db() as db:
        a, b, c = _brand(db, 1), _brand(db, 2), _brand(db, 3)
        ja = CrawlJob(brand=a, status="failed", page_crawl_status="completed",
                      interaction_status="not_attempted", failure_reason=INTERRUPTED)
        jb = CrawlJob(brand=b, status="completed", page_crawl_status="completed", interaction_status="opened")
        jc_old = CrawlJob(brand=c, status="failed", interaction_status="not_attempted", failure_reason=INTERRUPTED)
        db.add_all([ja, jb, jc_old])
        db.flush()
        jc_new = CrawlJob(brand=c, status="completed", interaction_status="opened")  # newer job supersedes
        db.add(jc_new)
        db.flush()
        for j in (ja, jb, jc_old, jc_new):
            _page(db, j, "/contact")
        db.commit()
        ids = pipeline.resumable_job_ids([a.id, b.id, c.id])
    assert ids == [ja.id]


@db_required
def test_chat_stage_skips_completed_attempts(rollback_db, monkeypatch, tmp_path):
    with rollback_db() as db:
        b = _brand(db, 4)
        job = CrawlJob(brand=b, status="failed", page_crawl_status="completed",
                       interaction_status="not_attempted", failure_reason=INTERRUPTED)
        db.add(job)
        db.flush()
        first = _page(db, job, "/contact-us", "contact", 1)
        second = _page(db, job, "/help", "support", 1)
        db.add_all([
            ChatInteraction(crawl_job_id=job.id, page_url=first, method="js_scenario", status="opened"),
            ChatInteraction(crawl_job_id=job.id, page_url=first, method="playwright", status="failed"),
        ])
        db.commit()
        job_id = job.id

    async def no_js(*a, **k):  # must not run: JS Scenario already recorded
        raise AssertionError("JS Scenario repeated")

    calls = []

    class FakePW:
        async def interact(self, url, depth, out_dir, tag, **kw):
            calls.append(url)
            return ChatResult(page_url=url, method="playwright", status="launcher_not_found")

    monkeypatch.setattr(pipeline, "run_js_scenario", no_js)
    guard = MemoryGuard(1, probe=lambda: 10_000)
    asyncio.run(pipeline._chat_stage(None, FakePW(), job_id, tmp_path, "r4.example", guard))
    assert calls == [second]
    with rollback_db() as db:
        n = len(db.scalars(select(ChatInteraction).where(ChatInteraction.crawl_job_id == job_id)).all())
    assert n == 3  # two preserved + one new; nothing duplicated


@db_required
def test_chat_stage_stops_on_low_memory(rollback_db, tmp_path):
    with rollback_db() as db:
        b = _brand(db, 5)
        job = CrawlJob(brand=b, status="running")
        db.add(job)
        db.flush()
        _page(db, job, "/contact")
        db.commit()
        job_id = job.id

    class FakePW:
        async def interact(self, *a, **k):
            raise AssertionError("browser started despite low memory")

    guard = MemoryGuard(800, probe=lambda: 100)
    asyncio.run(pipeline._chat_stage(None, FakePW(), job_id, tmp_path, "r5.example", guard))
    assert guard.tripped_reason
