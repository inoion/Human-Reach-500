"""Retry Phase 2 brands whose latest job ended as *failed* (proxy/network errors): a fresh crawl under the
same job id.

Blocked brands (CAPTCHA, robots.txt, sign-in) end as 'partial'/'blocked', not 'failed', and are never
retried: nothing is bypassed. The failed attempt's page rows are removed so the crawl can run again (they
are re-fetched); a job that already has evidence or chat results is left alone. Credits spent by the failed
attempt stay in the job's total. Spending is capped by --limit (default: what is left of the Phase 2 budget).

Usage (only when no other batch runner is active):  python -m scripts.retry_failed [--limit N]
"""
import argparse
import asyncio
import json

from sqlalchemy import delete, func, select

from app.core.config import get_settings
from app.db.models import ChatInteraction, CrawledPage, CrawlJob, Evidence, ResearchBatch
from app.db.session import SessionLocal
from app.pipeline import run_jobs
from app.research import BatchLock, job_credits, phase2_credits, sync_statuses, verify_integrity


def pick(db) -> list[CrawlJob]:
    p2 = set(db.scalars(select(ResearchBatch.batch_id).where(ResearchBatch.phase == 2)))
    latest = select(CrawlJob.brand_id, func.max(CrawlJob.id).label("jid")).group_by(CrawlJob.brand_id).subquery()
    out = []
    for j in db.scalars(select(CrawlJob).join(latest, CrawlJob.id == latest.c.jid).order_by(CrawlJob.id)):
        if j.batch_id not in p2 or j.status != "failed":
            continue
        has_results = db.scalar(select(func.count()).select_from(Evidence).where(Evidence.crawl_job_id == j.id)) \
            or db.scalar(select(func.count()).select_from(ChatInteraction).where(ChatInteraction.crawl_job_id == j.id))
        if not has_results:
            out.append(j)
    return out


async def main(limit: int | None) -> None:
    s = get_settings()
    with BatchLock():
        with SessionLocal() as db:
            if limit is None:
                limit = s.phase2_credit_budget - phase2_credits(db)
            jobs = pick(db)
            prior = {j.id: (j.credits_used or 0, j.playwright_credits_estimated or 0, j.brand_id,
                            (j.failure_reason or "")[:100]) for j in jobs}
            for j in jobs:
                db.execute(delete(CrawledPage).where(CrawledPage.crawl_job_id == j.id))
                j.status, j.failure_reason = "queued", None
            db.commit()
        print(f"retrying {len(prior)} failed brands, credit limit {limit}")
        if not prior or limit < s.max_credits_per_brand:
            print("nothing to do (no failed brands or no budget left)")
            return
        stats = await run_jobs(list(prior), actions={jid: "start" for jid in prior}, batch_limit=limit)
        results = []
        with SessionLocal() as db:
            for jid, (cu, pw, _bid, was) in prior.items():
                j = db.get(CrawlJob, jid)
                j.credits_used = (j.credits_used or 0) + cu          # keep the failed attempt's credits
                j.playwright_credits_estimated = (j.playwright_credits_estimated or 0) + pw
                results.append({"job": jid, "status": j.status, "credits_total": job_credits(j), "was": was})
            db.commit()
            sync_statuses(db, [b for (_c, _p, b, _w) in prior.values()])
            issues = verify_integrity(db)
    print(json.dumps({k: stats.get(k) for k in ("proxy_api_credits", "requests", "stop_reason",
                                                 "deferred_brand_ids")}, default=str))
    print(json.dumps(results, indent=1))
    print("integrity:", issues or "ok")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    asyncio.run(main(ap.parse_args().limit))
