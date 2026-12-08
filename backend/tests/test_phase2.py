"""Phase 2 (500-brand expansion): master list, batch selection, resume, stop controls, progress, exports.

Reads the real DB; anything written is rolled back. No ScrapeOps requests are made.
"""
import asyncio
import csv
import io
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app import pipeline, research
from app.analysis.scoring import summarize
from app.core.config import PROJECT_ROOT
from app.core.memory import MemoryGuard
from app.crawler.master_list import INDUSTRY_GROUPS, MASTER_BRANDS, PHASE1_GROUP, RESERVE_BRANDS
from app.db.models import Brand, ChatInteraction, CrawledPage, CrawlJob, ResearchBatch, ScoreHistory
from app.db.session import engine
from app.main import app

client = TestClient(app)


@pytest.fixture()
def rollback_db(monkeypatch):
    """A session whose writes are rolled back; pipeline/research code is pointed at the same transaction."""
    conn = engine.connect()
    trans = conn.begin()
    factory = sessionmaker(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)
    monkeypatch.setattr(pipeline, "SessionLocal", factory)
    db = factory()
    try:
        yield db
    finally:
        db.close()
        trans.rollback()
        conn.close()


@pytest.fixture()
def test_brands(rollback_db):
    """Isolated, never-crawled Phase 2 brands created inside the rolled-back transaction.
    Tests no longer depend on unresearched brands existing in the live DB (all 500 are researched now).
    Negative master ranks put them ahead of any real eligible brand; .invalid domains are never contacted."""
    db = rollback_db
    brands = [Brand(name=f"ZZ Test Brand {i}", industry="Test", website=f"https://test-brand-{i}.invalid/",
                    domain=f"test-brand-{i}.invalid", homepage_url=f"https://test-brand-{i}.invalid/",
                    brand_key=f"zz-test-brand-{i}", industry_group="Test", master_rank=-100 + i, phase=2,
                    active=True, research_status="pending") for i in range(12)]
    db.add_all(brands)
    db.commit()
    return brands


# ------------------------------------------------------------------ master list
def test_master_list_500_unique():
    assert len(MASTER_BRANDS) == 500
    for field in ("name", "key", "domain", "rank"):
        assert len({b[field] for b in MASTER_BRANDS}) == 500, field
    assert {b["industry_group"] for b in MASTER_BRANDS} == set(INDUSTRY_GROUPS)
    assert all(b["homepage_url"].startswith("https://") for b in MASTER_BRANDS)
    assert {b["name"] for b in MASTER_BRANDS if b["phase"] == 1} == set(PHASE1_GROUP)
    assert not {b["domain"] for b in RESERVE_BRANDS} & {b["domain"] for b in MASTER_BRANDS}
    counts = [sum(1 for b in MASTER_BRANDS if b["industry_group"] == g) for g in INDUSTRY_GROUPS]
    assert min(counts) >= 25 and max(counts) <= 35  # balanced mix


def test_master_list_in_db_and_phase1_unchanged():
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(Brand).where(Brand.brand_key.is_not(None))) == 500
        p1 = db.scalars(select(Brand).where(Brand.phase == 1)).all()
        assert {b.name for b in p1} == set(PHASE1_GROUP)
        # original Phase 1 fields kept (e.g. industry label from the initial study)
        assert {b.name: b.industry for b in p1}["Delta Air Lines"] == "Airline"
        assert db.scalar(select(func.count()).select_from(ScoreHistory).where(
            ScoreHistory.brand_id.in_([b.id for b in p1]), ScoreHistory.scoring_version == "v1")) == 10


# ------------------------------------------------------------------ batch selection
def test_next_batch_excludes_phase1_and_crawled(rollback_db, test_brands):
    db = rollback_db
    picked = asyncio.run(research.select_next_batch(db, 10, validate=False))
    assert len(picked) == 10
    crawled = set(db.scalars(select(CrawlJob.brand_id)))
    assert all(b.phase == 2 and b.id not in crawled for b in picked)
    assert {b.id for b in picked} <= {b.id for b in test_brands}
    assert [b.master_rank for b in picked] == sorted(b.master_rank for b in picked)


def test_batch_size_limits(rollback_db):
    for bad in (0, 201, 500):
        with pytest.raises(ValueError):
            research.check_batch_size(bad)
        with pytest.raises(ValueError):
            asyncio.run(research.select_next_batch(rollback_db, bad, validate=False))
    ids = list(rollback_db.scalars(select(Brand.id).where(Brand.phase == 2).limit(201)))
    with pytest.raises(ValueError):
        pipeline.create_jobs(ids)            # 201 brands
    with pytest.raises(ValueError):
        pipeline.create_jobs(None)           # "all brands" is no longer allowed
    p1 = list(rollback_db.scalars(select(Brand.id).where(Brand.phase == 1).limit(1)))
    with pytest.raises(ValueError):
        pipeline.create_jobs(p1)             # already researched: never re-crawled automatically
    assert client.post("/api/crawls/start", json={"brand_ids": None}).status_code == 400


def test_invalid_website_is_skipped(rollback_db, test_brands, monkeypatch):
    db = rollback_db
    first = db.scalars(research.eligible_query()).first()

    async def fake_validate(url, domain, timeout=20.0):
        return (False, "invalid: cannot connect") if url == first.homepage_url else (True, "ok: HTTP 200")
    monkeypatch.setattr(research, "validate_website", fake_validate)
    picked = asyncio.run(research.select_next_batch(db, 3))
    assert first.id not in {b.id for b in picked} and len(picked) == 3
    assert first.website_check.startswith("invalid")


# ------------------------------------------------------------------ resume
def _fake_job(db, brand, status, reason=None, pages=0, batch="test-batch"):
    j = CrawlJob(brand_id=brand.id, batch_id=batch, status=status, failure_reason=reason)
    db.add(j)
    db.flush()
    for i in range(pages):
        db.add(CrawledPage(crawl_job_id=j.id, url=f"{brand.homepage_url}p{i}", normalized_url=f"{brand.homepage_url}p{i}",
                           depth=1, http_status=200, content_quality="ok", page_type="support"))
    db.flush()
    return j


def test_resume_plan_never_recrawls(rollback_db, test_brands):
    db = rollback_db
    b = db.scalars(research.eligible_query().limit(4)).all()
    done = _fake_job(db, b[0], "completed", pages=3)
    stopped = _fake_job(db, b[1], "failed", "stopped gracefully: available memory 500 MB", pages=3)
    never = _fake_job(db, b[2], "queued")
    hard_fail = _fake_job(db, b[3], "failed", "homepage HTTP 500")
    plan = research.plan_resume(db, "test-batch")
    assert plan == {done.id: "skip", stopped.id: "resume", never.id: "start", hard_fail.id: "skip"}
    assert research.research_status(stopped, False) == "interrupted"


def test_resume_skips_stored_chat_attempts(rollback_db, test_brands):
    """A resumed job reuses saved pages and never repeats a stored chat attempt (no duplicates)."""
    db = rollback_db
    brand = db.scalars(research.eligible_query()).first()
    job = _fake_job(db, brand, "failed", "interrupted: test", pages=2)
    pages = db.scalars(select(CrawledPage).where(CrawledPage.crawl_job_id == job.id)).all()
    db.add(ChatInteraction(crawl_job_id=job.id, page_url=pages[0].url, method="js_scenario", status="no_chat_detected"))
    for p in pages:
        db.add(ChatInteraction(crawl_job_id=job.id, page_url=p.url, method="playwright", status="no_chat_detected"))
    db.commit()
    calls = []

    class PW:
        async def interact(self, *a, **k):
            calls.append(a)

    async def no_js(*a, **k):
        calls.append("js")
    import app.pipeline as pl
    orig = pl.run_js_scenario
    pl.run_js_scenario = no_js
    try:
        asyncio.run(pipeline._chat_stage(None, PW(), job.id, Path("."), brand.domain,
                                         pipeline.BatchControl(MemoryGuard(0, probe=lambda: 10_000))))
    finally:
        pl.run_js_scenario = orig
    assert calls == []
    n_pages = db.scalar(select(func.count()).select_from(CrawledPage).where(CrawledPage.crawl_job_id == job.id))
    n_chat = db.scalar(select(func.count()).select_from(ChatInteraction).where(ChatInteraction.crawl_job_id == job.id))
    assert (n_pages, n_chat) == (2, 3)


def test_no_duplicate_pages_or_chats_in_db():
    with Session(engine) as db:
        dup_pages = db.execute(select(CrawledPage.crawl_job_id, CrawledPage.normalized_url, func.count())
                               .group_by(CrawledPage.crawl_job_id, CrawledPage.normalized_url)
                               .having(func.count() > 1)).all()
        dup_chats = db.execute(select(ChatInteraction.crawl_job_id, ChatInteraction.method, ChatInteraction.page_url,
                                      func.count()).group_by(ChatInteraction.crawl_job_id, ChatInteraction.method,
                                                             ChatInteraction.page_url).having(func.count() > 1)).all()
        multi_jobs = db.execute(select(CrawlJob.brand_id).group_by(CrawlJob.brand_id).having(func.count() > 1)).all()
    assert not dup_pages and not dup_chats and not multi_jobs


# ------------------------------------------------------------------ stop controls
def test_memory_guard_and_failure_breaker():
    low = MemoryGuard(800, probe=lambda: 300)
    assert not low.ok() and "stopped gracefully" in low.tripped_reason
    ctl = pipeline.BatchControl(MemoryGuard(800, probe=lambda: 300))
    assert not ctl.ok() and ctl.tripped_reason.startswith("stopped gracefully")
    ctl = pipeline.BatchControl(MemoryGuard(800, probe=lambda: 5000), max_consecutive_failures=3)
    ctl.record("err"); ctl.record("err"); ctl.record(None); ctl.record("err"); ctl.record("err")
    assert ctl.ok()                                   # a success resets the counter
    ctl.record("ScrapeOps 401")
    assert not ctl.ok() and "3 consecutive brand failures" in ctl.tripped_reason


def test_stopped_job_is_resumable_not_failed(rollback_db, test_brands):
    db = rollback_db
    brand = db.scalars(research.eligible_query()).first()
    job = CrawlJob(brand_id=brand.id, batch_id="t", status="queued")
    db.add(job)
    db.commit()
    ctl = pipeline.BatchControl(MemoryGuard(800, probe=lambda: 100))
    asyncio.run(pipeline._run_one(None, None, job.id, asyncio.Semaphore(1), True, ctl))
    db.refresh(job)
    assert job.status == "failed" and research.is_resumable(job)
    assert research.research_status(job, False) == "interrupted"


# ------------------------------------------------------------------ scoring + evidence
def test_v2_scores_consistent_for_all_researched(rollback_db):
    db = rollback_db
    jobs = db.scalars(select(CrawlJob).where(CrawlJob.status.in_(["completed", "partial"]))).all()
    assert jobs
    for j in jobs:
        stored = db.scalar(select(ScoreHistory).where(ScoreHistory.crawl_job_id == j.id,
                                                      ScoreHistory.scoring_version == "v2"))
        assert stored is not None, j.id
        before = (stored.total_score, stored.provisional)
        fresh = summarize(db, j)
        assert (fresh.total_score, fresh.provisional) == before, j.id
        assert fresh.total_score is None or 0 <= fresh.total_score <= 100


def test_evidence_files_exist_for_researched():
    for b in client.get("/api/brands").json():
        d = client.get(f"/api/brands/{b['id']}").json()["latest"]
        if not d:
            continue
        files = [e["file_path"] for e in d["evidence"] if e["file_path"]]
        files += [s for c in d["chat_interactions"] for s in (c["screenshots"] or [])]
        files += [p["html_path"] for p in d["pages"] if p["html_path"]]
        for f in files:
            assert (PROJECT_ROOT / f).is_file(), f
        for e in d["evidence"]:
            assert e["source_url"].startswith("http")


# ------------------------------------------------------------------ progress + exports
def test_progress_calculations():
    p = client.get("/api/progress").json()
    parts = ("completed", "pending", "in_progress", "interrupted", "partial", "blocked", "failed")
    assert p["target_brands"] == 500 and sum(p[k] for k in parts) == 500
    assert p["completion_pct"] == round(100 * p["completed"] / 500, 1)
    assert sum(i["total"] for i in p["industries"]) == 500 and len(p["industries"]) == 16
    assert sum(i["completed"] for i in p["industries"]) == p["completed"]
    assert p["credits_used_total"] == sum(b["credits_used"] for b in p["batches"])
    assert any(b["phase"] == 1 and b["brands"] == 10 for b in p["batches"])
    with Session(engine) as db:
        assert p["credits_used_total"] == db.scalar(select(func.sum(CrawlJob.credits_used
                                                                    + CrawlJob.playwright_credits_estimated)))
    # research_status rules
    J = lambda **k: SimpleNamespace(**{"status": "completed", "limitations": None, "interaction_status": "opened",  # noqa: E731
                                       "pages_crawled": 5, "page_crawl_status": "completed", "failure_reason": None,
                                       "human_option_status": "not_verified", "ai_assistant_status": "not_verified",
                                       "phone_number": "1-800-555-0100", "phone_visible": True,
                                       "phone_classification": "general_support", **k})
    assert research.research_status(None, False) == "pending"
    assert research.research_status(J(), True) == "completed"
    assert research.research_status(J(), False) == "partial"            # no v2 score -> not completed
    assert research.research_status(J(human_option_status=None), True) == "partial"
    assert research.research_status(J(phone_number=None, phone_visible=None), True) == "partial"  # phone not verified
    assert research.research_status(J(phone_number=None, phone_visible=False), True) == "completed"  # none found
    assert research.research_status(J(phone_classification="not_verified"), True) == "partial"
    assert research.research_status(J(status="partial", interaction_status="blocked"), True) == "blocked"
    assert research.research_status(J(status="running"), False) == "in_progress"
    assert research.research_status(J(status="failed", failure_reason="homepage HTTP 500"), False) == "failed"


def _rows(url):
    r = client.get(url)
    assert r.status_code == 200
    return list(csv.DictReader(io.StringIO(r.text)))


def test_csv_exports():
    master = _rows("/api/brands/export?scope=master")
    assert len(master) == 500 and len({r["brand_key"] for r in master}) == 500
    researched = _rows("/api/brands/export")
    api = client.get("/api/brands").json()
    assert len(researched) == len(api) and {r["brand"] for r in researched} == {b["name"] for b in api}
    completed = _rows("/api/brands/export?scope=completed")
    assert completed and all(r["research_status"] == "completed" for r in completed)
    assert len(completed) == client.get("/api/progress").json()["completed"]
    for bt in client.get("/api/batches").json():
        rows = _rows(f"/api/brands/export?batch={bt['batch_id']}")
        assert len(rows) == bt["brands"] and all(r["batch_id"] == bt["batch_id"] for r in rows)
    assert client.get("/api/brands/export?scope=bogus").status_code == 400
    assert client.get("/api/brands/export?batch=nope").status_code == 404
    with Session(engine) as db:
        assert db.scalar(select(func.count()).select_from(ResearchBatch)) == len(client.get("/api/batches").json())


def test_deferred_job_is_removed_and_brand_stays_pending(rollback_db, test_brands):
    db = rollback_db
    brand = db.scalars(research.eligible_query()).first()
    job = CrawlJob(brand_id=brand.id, batch_id="t-defer", status="queued")
    db.add(job)
    db.commit()
    jid, bid = job.id, brand.id
    g = pipeline.BatchControl(MemoryGuard(1, probe=lambda: 10_000), client=SimpleNamespace(batch_meter=None,
                              consecutive_errors=0), per_brand=30, per_batch=10, estimate=15)
    asyncio.run(pipeline._run_one(None, None, jid, asyncio.Semaphore(1), True, g))
    assert g.deferred == [bid]
    db.expire_all()
    assert db.get(CrawlJob, jid) is None
    assert bid in {b.id for b in db.scalars(research.eligible_query())}
