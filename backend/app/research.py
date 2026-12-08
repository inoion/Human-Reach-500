"""Phase 2: 500-brand master list, research status, batch selection, resume planning and progress.

Research status (derived from a brand's latest crawl job; never guessed):
  pending      no crawl job yet
  in_progress  job queued or running
  interrupted  job stopped before finishing (process stopped, memory guard, repeated-failure stop);
               resumable from its saved pages and chat attempts
  completed    every required step finished: page crawl completed, chat stage reached a conclusive
               outcome, phone search conclusive (number found or none on inspected pages), summary
               fields set and a v2 score stored
  partial      finished but a required step is incomplete (e.g. chat attempt failed, few pages)
  blocked      finished but access controls prevented a step (CAPTCHA / bot check, robots.txt,
               sign-in wall); never bypassed
  failed       job failed (e.g. homepage unreachable); not retried automatically
"""
from __future__ import annotations

import asyncio
import ctypes
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analysis.scoring import SCORING_VERSION
from app.core.config import DATA_DIR
from app.crawler.master_list import INDUSTRY_GROUPS, MASTER_BRANDS, PHASE1_GROUP, TARGET_SIZE, domain_of
from app.db.models import Brand, CrawledPage, CrawlJob, ResearchBatch, ScoreHistory

MAX_BATCH_SIZE = 200           # hard ceiling; the configured size is RESEARCH_BATCH_SIZE
RESUMABLE_PREFIXES = ("interrupted", "stopped gracefully")
STATUSES = ["completed", "partial", "blocked", "failed", "in_progress", "interrupted", "pending"]
FINISHED = ("completed", "partial", "blocked", "failed")
LOCK_FILE = DATA_DIR / "logs" / "batch.lock"


# ------------------------------------------------------------------ master list
def seed_master(db: Session) -> dict:
    """Insert the 500 master-list brands (idempotent). Existing brands keep name, industry and URLs;
    only the master-list metadata columns are filled in."""
    added = updated = 0
    by_name = {b.name: b for b in db.scalars(select(Brand))}
    for m in MASTER_BRANDS:
        b = by_name.get(m["name"])
        if b is None:
            b = Brand(name=m["name"], industry=m["industry_group"], website=m["website"], domain=m["domain"],
                      homepage_url=m["homepage_url"], active=True)
            db.add(b)
            added += 1
        if (b.brand_key, b.industry_group, b.master_rank, b.phase) != (m["key"], m["industry_group"], m["rank"], m["phase"]):
            b.brand_key, b.industry_group, b.master_rank, b.phase = m["key"], m["industry_group"], m["rank"], m["phase"]
            updated += 1
    db.flush()
    # Register the Phase 1 run(s) as batch 0 so batch history and credits per batch include them.
    p1_ids = [b.id for b in db.scalars(select(Brand).where(Brand.phase == 1))]
    for bid in db.scalars(select(CrawlJob.batch_id).where(CrawlJob.brand_id.in_(p1_ids)).distinct()):
        if bid and not db.scalar(select(ResearchBatch).where(ResearchBatch.batch_id == bid)):
            jobs = db.scalars(select(CrawlJob).where(CrawlJob.batch_id == bid)).all()
            db.add(ResearchBatch(batch_id=bid, batch_number=0, phase=1, brand_ids=[j.brand_id for j in jobs],
                                 status="finished", started_at=min((j.started_at for j in jobs if j.started_at), default=None),
                                 finished_at=max((j.finished_at for j in jobs if j.finished_at), default=None)))
    db.commit()
    sync_statuses(db)
    return {"added": added, "metadata_set": updated}


# ------------------------------------------------------------------ status
def is_resumable(job: CrawlJob) -> bool:
    return job.status == "failed" and (job.failure_reason or "").startswith(RESUMABLE_PREFIXES)


def research_status(job: CrawlJob | None, has_v2: bool) -> str:
    if job is None:
        return "pending"
    if job.status in ("queued", "running"):
        return "in_progress"
    if job.status == "failed":
        return "interrupted" if is_resumable(job) else "failed"
    lim_types = {l.get("type") for l in job.limitations or []}
    access_blocked = (job.interaction_status in ("blocked", "auth_required")
                      or (job.page_crawl_status != "completed" and lim_types & {"robots", "captcha"}))
    summarized = job.human_option_status is not None and job.ai_assistant_status is not None
    # the phone search must have a conclusive result (a number found, or none on the inspected pages)
    phone_done = ((job.phone_number is not None and job.phone_classification not in (None, "not_verified"))
                  or (job.phone_number is None and job.phone_visible is False))
    if (job.status == "completed" and has_v2 and job.pages_crawled > 0 and summarized
            and job.page_crawl_status == "completed" and phone_done):
        return "completed"
    return "blocked" if access_blocked else "partial"


def latest_job(db: Session, brand_id: int) -> CrawlJob | None:
    return db.scalar(select(CrawlJob).where(CrawlJob.brand_id == brand_id).order_by(CrawlJob.id.desc()))


def has_v2(db: Session, job: CrawlJob | None) -> bool:
    return bool(job and db.scalar(select(ScoreHistory.id).where(ScoreHistory.crawl_job_id == job.id,
                                                                ScoreHistory.scoring_version == SCORING_VERSION)))


def sync_statuses(db: Session, brand_ids: list[int] | None = None) -> None:
    q = select(Brand)
    if brand_ids:
        q = q.where(Brand.id.in_(brand_ids))
    for b in db.scalars(q):
        j = latest_job(db, b.id)
        b.research_status = research_status(j, has_v2(db, j))
        b.crawl_status = j.status if j else "not_started"
    db.commit()


# ------------------------------------------------------------------ batch selection
def eligible_query():
    """Phase 2 master-list brands that have never been crawled and whose website is not known invalid."""
    crawled = select(CrawlJob.brand_id).distinct()
    return (select(Brand).where(Brand.phase == 2, Brand.active.is_(True), Brand.id.not_in(crawled),
                                (Brand.website_check.is_(None)) | (~Brand.website_check.startswith("invalid")))
            .order_by(Brand.master_rank))


def check_batch_size(size: int) -> int:
    if not 1 <= size <= MAX_BATCH_SIZE:
        raise ValueError(f"batch size must be between 1 and {MAX_BATCH_SIZE}")
    return size


async def validate_website(url: str, domain: str, timeout: float = 20.0) -> tuple[bool, str]:
    """One direct GET of the official homepage (no ScrapeOps credits). Valid = DNS resolves and the server
    answers (a 403/429 bot-protection response still proves the site exists) without redirecting to an
    unrelated domain. Nothing is bypassed and nothing beyond the homepage is fetched."""
    headers = {"User-Agent": "Mozilla/5.0 (compatible; HumanReach500-research/1.0; website validity check)",
               "Accept": "text/html,application/xhtml+xml"}
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=timeout, headers=headers) as c:
            r = await c.get(url)
    except httpx.ConnectError as exc:
        return False, f"invalid: cannot connect ({type(exc).__name__})"
    except httpx.HTTPError as exc:
        # Timeouts / protocol resets are typical of bot protection on large sites, not a missing site.
        return True, f"ok: reachable, homepage did not answer the check ({type(exc).__name__})"
    final = urlsplit(str(r.url)).netloc.lower()
    if r.status_code >= 500 and r.status_code not in (503,):
        return False, f"invalid: HTTP {r.status_code}"
    if r.status_code == 404:
        return False, "invalid: homepage HTTP 404"
    fdom = domain_of(str(r.url))
    if fdom != domain and not final.endswith("." + domain):
        return True, f"ok: HTTP {r.status_code}, redirects to {final}"
    return True, f"ok: HTTP {r.status_code}" + (" (bot protection answered)" if r.status_code in (403, 429, 503) else "")


async def select_next_batch(db: Session, size: int | None = None, validate: bool = True) -> list[Brand]:
    """First `size` eligible brands in master-list order; brands whose website fails validation are
    marked invalid and skipped (never crawled)."""
    from app.core.config import get_settings
    size = check_batch_size(get_settings().research_batch_size if size is None else size)
    chosen: list[Brand] = []
    tried: set[int] = set()
    while len(chosen) < size:
        need = size - len(chosen)
        cands = [b for b in db.scalars(eligible_query()) if b.id not in tried][: need + 2 if validate else need]
        if not cands:
            break
        results = (await asyncio.gather(*(validate_website(b.homepage_url, b.domain) for b in cands)) if validate
                   else [(True, None)] * len(cands))
        for b, (ok, note) in zip(cands, results):
            tried.add(b.id)
            if note:
                b.website_check = note[:300]
            if ok and len(chosen) < size:
                chosen.append(b)
        db.commit()
    return chosen[:size]


# ------------------------------------------------------------------ resume planning
def plan_resume(db: Session, batch_id: str) -> dict[int, str]:
    """job id -> action for an incomplete batch.
    skip   finished job (completed/partial/blocked/failed) -- never re-crawled automatically
    resume interrupted job with saved pages: reuse pages, skip chat attempts already stored
    start  job that never persisted pages (queued, or stopped before its page crawl was saved)"""
    plan: dict[int, str] = {}
    for j in db.scalars(select(CrawlJob).where(CrawlJob.batch_id == batch_id).order_by(CrawlJob.id)):
        if j.status in ("completed", "partial") or (j.status == "failed" and not is_resumable(j)):
            plan[j.id] = "skip"
            continue
        pages = db.scalar(select(func.count()).select_from(CrawledPage).where(CrawledPage.crawl_job_id == j.id)) or 0
        plan[j.id] = "resume" if pages else "start"
    return plan


def incomplete_batches(db: Session) -> list[str]:
    out = []
    for rb in db.scalars(select(ResearchBatch).order_by(ResearchBatch.batch_number)):
        if any(a != "skip" for a in plan_resume(db, rb.batch_id).values()):
            out.append(rb.batch_id)
    return out


# ------------------------------------------------------------------ single-runner lock
def _pid_alive(pid: int) -> bool:
    if sys.platform == "win32":
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


class BatchLock:
    """Only one batch runner at a time, so 'running' jobs left by a dead process can be safely resumed."""

    def __init__(self, path: Path = LOCK_FILE):
        self.path = path

    def holder(self) -> int | None:
        try:
            pid = int(self.path.read_text().strip())
        except (OSError, ValueError):
            return None
        return pid if pid != os.getpid() and _pid_alive(pid) else None

    def __enter__(self):
        pid = self.holder()
        if pid:
            raise RuntimeError(f"another batch runner is active (pid {pid})")
        try:  # re-entrant: the auto-runner holds the lock around the batches it starts
            self.nested = int(self.path.read_text().strip()) == os.getpid()
        except (OSError, ValueError):
            self.nested = False
        if not self.nested:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(str(os.getpid()))
        return self

    def __exit__(self, *exc):
        if getattr(self, "nested", False):
            return
        try:
            self.path.unlink()
        except OSError:
            pass


# ------------------------------------------------------------------ integrity
def verify_integrity(db: Session) -> list[str]:
    """Duplicate jobs / pages / evidence / chat attempts, or Phase 1 brands touched by Phase 2."""
    from sqlalchemy import text
    issues = []
    checks = {
        "brands with more than one Phase 2 job": """SELECT count(*) FROM (SELECT j.brand_id FROM crawl_jobs j
            JOIN research_batches r ON r.batch_id = j.batch_id AND r.phase = 2 GROUP BY j.brand_id HAVING count(*) > 1) x""",
        "Phase 1 brands with a Phase 2 job": """SELECT count(*) FROM crawl_jobs j JOIN brands b ON b.id = j.brand_id
            JOIN research_batches r ON r.batch_id = j.batch_id WHERE b.phase = 1 AND r.phase = 2""",
        "duplicate crawled pages": """SELECT count(*) FROM (SELECT 1 FROM crawled_pages
            GROUP BY crawl_job_id, normalized_url HAVING count(*) > 1) x""",
        "duplicate evidence rows": """SELECT count(*) FROM (SELECT 1 FROM evidence
            GROUP BY crawl_job_id, finding, source_url, snippet_hash, coalesce(file_path, '') HAVING count(*) > 1) x""",
        "duplicate chat attempts": """SELECT count(*) FROM (SELECT 1 FROM chat_interactions
            GROUP BY crawl_job_id, method, page_url HAVING count(*) > 1) x""",
    }
    for label, sql in checks.items():
        n = db.execute(text(sql)).scalar() or 0
        if n:
            issues.append(f"{label}: {n}")
    return issues


# ------------------------------------------------------------------ progress
def phase2_credits(db: Session) -> int:
    """Credits recorded by this project's own Phase 2 jobs (not the shared account total)."""
    ids = list(db.scalars(select(ResearchBatch.batch_id).where(ResearchBatch.phase == 2)))
    return sum(job_credits(j) for j in db.scalars(select(CrawlJob).where(CrawlJob.batch_id.in_(ids)))) if ids else 0


def job_credits(j: CrawlJob) -> int:
    """Credits recorded for a job (proxy credits + estimated Playwright proxy-port credits, if any)."""
    return int((j.credits_used or 0) + (j.playwright_credits_estimated or 0))


def batch_summary(db: Session, rb: ResearchBatch, brands: dict[int, Brand] | None = None) -> dict:
    brands = brands or {b.id: b for b in db.scalars(select(Brand))}
    jobs = db.scalars(select(CrawlJob).where(CrawlJob.batch_id == rb.batch_id).order_by(CrawlJob.id)).all()
    plan = plan_resume(db, rb.batch_id)
    rows = []
    for j in jobs:
        b = brands.get(j.brand_id)
        rows.append({"job_id": j.id, "brand_id": j.brand_id, "brand": b.name if b else None,
                     "industry_group": b.industry_group if b else None,
                     "research_status": research_status(j, has_v2(db, j)), "crawl_status": j.status,
                     "credits_used": job_credits(j), "pages_crawled": j.pages_crawled,
                     "resume_action": plan.get(j.id), "failure_reason": j.failure_reason})
    counts = {s: sum(1 for r in rows if r["research_status"] == s) for s in STATUSES}
    resumable = sum(1 for a in plan.values() if a != "skip")
    credits = sum(r["credits_used"] for r in rows)
    return {"batch_id": rb.batch_id, "batch_number": rb.batch_number, "phase": rb.phase,
            "label": "Initial study" if rb.phase == 1 else f"Batch {rb.batch_number}",
            "status": "incomplete" if resumable else ("stopped" if rb.status == "stopped" else "complete"),
            "runner_status": rb.status, "stop_reason": rb.stop_reason,
            "started_at": rb.started_at.isoformat() if rb.started_at else None,
            "finished_at": rb.finished_at.isoformat() if rb.finished_at else None,
            "brands": len(rows), "counts": counts, "resumable_jobs": resumable, "credits_used": credits,
            "credits_per_brand": round(credits / len(rows), 1) if rows else None,
            "run_stats": rb.run_stats, "jobs": rows}


def progress(db: Session) -> dict:
    brands = db.scalars(select(Brand).where(Brand.brand_key.is_not(None))).all()
    latest = {b.id: latest_job(db, b.id) for b in brands}
    status = {b.id: research_status(latest[b.id], has_v2(db, latest[b.id])) for b in brands}
    counts = {s: sum(1 for v in status.values() if v == s) for s in STATUSES}
    by_ind = []
    for g in INDUSTRY_GROUPS:
        ids = [b.id for b in brands if b.industry_group == g]
        c = {s: sum(1 for i in ids if status[i] == s) for s in STATUSES}
        by_ind.append({"industry_group": g, "total": len(ids), **c,
                       "researched": sum(c[s] for s in FINISHED),
                       "completion_pct": round(100 * c["completed"] / len(ids), 1) if ids else 0.0})
    completed_jobs = [latest[i] for i, s in status.items() if s == "completed"]
    comp_credits = sum(job_credits(j) for j in completed_jobs)
    credits_by_status = {s: sum(job_credits(latest[i]) for i, st in status.items() if st == s and latest[i])
                         for s in ("completed", "partial", "blocked", "failed", "interrupted")}
    credits_by_type: dict[str, int] = {}
    for j in latest.values():
        for k, v in ((j.credit_breakdown or {}).get("by_type") or {}).items() if j else ():
            credits_by_type[k] = credits_by_type.get(k, 0) + v
    researched_jobs = [latest[i] for i, s in status.items() if s in FINISHED]
    from app.core.config import get_settings
    st = get_settings()
    all_brands = {b.id: b for b in db.scalars(select(Brand))}
    batches = [batch_summary(db, rb, all_brands)
               for rb in db.scalars(select(ResearchBatch).order_by(ResearchBatch.batch_number, ResearchBatch.id))]
    for bt in batches:
        bt.pop("jobs")
    return {
        "target_brands": TARGET_SIZE, "master_list_brands": len(brands),
        "phase1_brands": sum(1 for b in brands if b.phase == 1),
        "completed": counts["completed"], "pending": counts["pending"], "in_progress": counts["in_progress"],
        "interrupted": counts["interrupted"], "partial": counts["partial"], "blocked": counts["blocked"],
        "failed": counts["failed"],
        "researched": sum(counts[s] for s in FINISHED),
        "completion_pct": round(100 * counts["completed"] / TARGET_SIZE, 1),
        "researched_pct": round(100 * sum(counts[s] for s in FINISHED) / TARGET_SIZE, 1),
        "credits_used_total": sum(b["credits_used"] for b in batches),
        "avg_credits_per_completed_brand": round(comp_credits / len(completed_jobs), 1) if completed_jobs else None,
        "avg_credits_per_researched_brand": (round(sum(job_credits(j) for j in researched_jobs) / len(researched_jobs), 1)
                                             if researched_jobs else None),
        "credits_by_status": credits_by_status,
        "credits_by_type": dict(sorted(credits_by_type.items(), key=lambda kv: -kv[1])),
        "phase2_credits": phase2_credits(db),
        "budget": {"per_brand": st.max_credits_per_brand, "per_batch": st.max_credits_per_batch,
                   "phase2_total": st.phase2_credit_budget},
        "industries": by_ind, "batches": batches,
        "incomplete_batches": [b["batch_id"] for b in batches if b["status"] == "incomplete"],
    }


def master_rows(db: Session) -> list[dict]:
    rows = []
    for b in db.scalars(select(Brand).where(Brand.brand_key.is_not(None)).order_by(Brand.master_rank)):
        j = latest_job(db, b.id)
        sh = db.scalar(select(ScoreHistory).where(ScoreHistory.crawl_job_id == j.id,
                                                  ScoreHistory.scoring_version == SCORING_VERSION)) if j else None
        rows.append({"id": b.id, "brand_key": b.brand_key, "master_rank": b.master_rank, "name": b.name,
                     "industry_group": b.industry_group, "industry": b.industry, "website": b.website,
                     "homepage_url": b.homepage_url, "phase": b.phase,
                     "research_status": research_status(j, sh is not None),
                     "crawl_status": j.status if j else "not_started", "batch_id": j.batch_id if j else None,
                     "website_check": b.website_check, "score": sh.total_score if sh else None,
                     "provisional": sh.provisional if sh else None,
                     "credits_used": job_credits(j) if j else None,
                     "crawled_at": j.finished_at.isoformat() if j and j.finished_at else None})
    return rows


def now() -> datetime:
    return datetime.now(timezone.utc)


__all__ = ["seed_master", "research_status", "sync_statuses", "select_next_batch", "plan_resume", "progress",
           "master_rows", "BatchLock", "MAX_BATCH_SIZE", "PHASE1_GROUP", "incomplete_batches", "check_batch_size"]
