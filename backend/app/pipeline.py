"""Batch orchestration: crawl (Stage B) -> chat interaction (Stage C) -> summary + score (Stage D).

Brands run concurrently (bounded by MAX_CONCURRENT_CRAWLS); request-level concurrency is bounded
by the client's adaptive global limiter and per-domain limiter; browser contexts by
PLAYWRIGHT_MAX_SESSIONS. A MemoryGuard stops new work gracefully when free RAM runs low.

`resume_jobs` finishes jobs whose page crawl was already persisted (e.g. a run interrupted before
chat interaction / scoring): stored pages are reused, completed chat attempts are skipped, and the
same crawl-job ids are kept so history and evidence stay intact.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import datetime, timezone
from urllib.parse import urlsplit

from sqlalchemy import func, select

from app.analysis.scoring import persist_chat, summarize
from app.chat.engine import PlaywrightChat, run_js_scenario
from app.core.config import PROJECT_ROOT, get_settings
from app.core.logging import redact
from app.core.memory import MemoryGuard, available_memory_mb, total_memory_mb
from app.crawler.engine import BrandCrawler, ok_pages_for_chat, rel
from app.db.models import Brand, ChatInteraction, CrawledPage, CrawlJob
from app.db.session import SessionLocal
from app.scraping.extract import normalize_url
from app.scraping.limits import AdaptiveBrandGate
from app.scraping.scrapeops_client import CreditMeter, ScrapeOpsClient, ScrapeOpsError, brand_meter

log = logging.getLogger("humanreach.pipeline")
CHAT_PAGES_PER_BRAND = 2
RESUME_NOTE = ("resumed: page crawl reused from the interrupted run; credits include stored page and "
               "chat-attempt credits (robots.txt fetches and retried attempts of the interrupted run were not logged)")


MAX_BATCH_SIZE = 200           # hard ceiling; the configured size is RESEARCH_BATCH_SIZE
MAX_CONSECUTIVE_FAILURES = 3


class BatchControl:
    """MemoryGuard-compatible stop control. Trips (stops all work gracefully) on low memory, repeated
    brand failures or repeated ScrapeOps request errors.

    Credits: every request is reserved against a hard batch meter (`batch_meter`, also attached to the
    client) as well as the brand's meter, so parallel requests can never exceed either budget. Brand
    *admission* uses an expected cost per brand (`estimate`, BRAND_CREDIT_ESTIMATE): a brand starts only if
    the batch's spent + reserved credits, plus the expected remaining spend of every running brand, plus
    the new brand's estimate fit the batch budget. Brands that cannot be afforded once nothing else is
    running are deferred (their unstarted job is removed and the brand stays pending for the next batch)."""

    def __init__(self, guard: MemoryGuard, max_consecutive_failures: int = MAX_CONSECUTIVE_FAILURES,
                 client: ScrapeOpsClient | None = None, per_brand: int | None = None,
                 per_batch: int | None = None, credits_before: int = 0, max_request_errors: int | None = None,
                 estimate: int | None = None):
        self.guard = guard
        self.max_failures = max_consecutive_failures
        self.consecutive_failures = 0
        self.tripped_reason: str | None = None
        self.client = client
        self.per_brand, self.per_batch = per_brand, per_batch
        self.estimate = min(per_brand or estimate or 1, estimate or per_brand or 1)
        self.max_request_errors = max_request_errors
        self.running: list[CreditMeter] = []
        self.deferred: list[int] = []
        self.budget_reason: str | None = None
        self.batch_meter = CreditMeter("batch", per_batch, spent=credits_before)
        if client is not None and per_batch:
            client.batch_meter = self.batch_meter

    def ok(self) -> bool:
        if self.tripped_reason:
            return False
        if not self.guard.ok():
            self.tripped_reason = self.guard.tripped_reason
        elif (self.client is not None and self.max_request_errors
              and self.client.consecutive_errors >= self.max_request_errors):
            self.tripped_reason = (f"stopped gracefully: {self.client.consecutive_errors} consecutive ScrapeOps "
                                   "request errors")
            log.warning(self.tripped_reason)
        return self.tripped_reason is None

    @property
    def inflight(self) -> int:
        return len(self.running)

    def batch_spent(self) -> int:
        return self.batch_meter.spent

    def committed(self) -> int:
        """Spent + in-flight reservations + expected remaining spend of the running brands."""
        outstanding = sum(max(0, self.estimate - m.spent - m.reserved) for m in self.running)
        return self.batch_meter.spent + self.batch_meter.reserved + outstanding

    def affordable(self) -> bool:
        if self.client is None or not self.per_batch or not self.per_brand:
            return True
        return self.committed() + self.estimate <= self.per_batch

    def can_start(self) -> bool:
        """False when the batch budget cannot afford another brand and nothing is running to free it."""
        if self.client is None or not self.per_batch or not self.per_brand:
            return True
        if not self.affordable() and self.inflight == 0:
            if not self.budget_reason:
                self.budget_reason = (f"batch credit budget reached ({self.batch_spent()} of {self.per_batch} "
                                      f"credits used); remaining brands deferred to the next batch")
                log.info(self.budget_reason)
            return False
        return True

    def start(self, meter: CreditMeter) -> None:
        self.running.append(meter)

    def finish(self, meter: CreditMeter) -> None:
        if meter in self.running:
            self.running.remove(meter)

    @property
    def stop_reason(self) -> str | None:
        """Only conditions that should stop the auto-runner (the batch budget just defers brands)."""
        return self.tripped_reason

    def record(self, failure: str | None) -> None:
        if failure is None:
            self.consecutive_failures = 0
            return
        if failure.startswith("stopped gracefully"):
            return
        self.consecutive_failures += 1
        if self.consecutive_failures >= self.max_failures and not self.tripped_reason:
            self.tripped_reason = (f"stopped gracefully: {self.consecutive_failures} consecutive brand failures "
                                   f"(last: {failure[:200]})")
            log.warning(self.tripped_reason)


def create_jobs(brand_ids: list[int] | None = None, batch_id: str | None = None) -> tuple[str, list[int]]:
    """Queue one job per brand. Requires an explicit list of at most MAX_BATCH_SIZE brands and refuses
    brands that already have a crawl job (a researched brand is never re-crawled automatically)."""
    if not brand_ids:
        raise ValueError("an explicit list of brand ids is required (use the batch runner to pick the next batch)")
    if len(set(brand_ids)) > MAX_BATCH_SIZE:
        raise ValueError(f"at most {MAX_BATCH_SIZE} brands per batch")
    batch = batch_id or datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    with SessionLocal() as db:
        done = set(db.scalars(select(CrawlJob.brand_id).where(CrawlJob.brand_id.in_(brand_ids))))
        if done:
            raise ValueError(f"brands already crawled (not re-crawled automatically): {sorted(done)}")
        q = select(Brand).where(Brand.active.is_(True), Brand.id.in_(brand_ids))
        brands = db.scalars(q.order_by(Brand.id)).all()
        jobs = [CrawlJob(brand_id=b.id, batch_id=batch, status="queued") for b in brands]
        db.add_all(jobs)
        db.commit()
        return batch, [j.id for j in jobs]


def resumable_job_ids(brand_ids: list[int] | None = None) -> list[int]:
    """Latest job per brand that has persisted pages but never reached chat/scoring."""
    with SessionLocal() as db:
        latest = (select(CrawlJob.brand_id, func.max(CrawlJob.id).label("jid"))
                  .group_by(CrawlJob.brand_id).subquery())
        jobs = db.scalars(select(CrawlJob).join(latest, CrawlJob.id == latest.c.jid).order_by(CrawlJob.id)).all()
        out = []
        for j in jobs:
            if brand_ids and j.brand_id not in brand_ids:
                continue
            has_pages = db.scalar(select(func.count()).select_from(CrawledPage)
                                  .where(CrawledPage.crawl_job_id == j.id)) or 0
            if has_pages and j.status == "failed" and j.interaction_status in (None, "not_attempted") \
                    and (j.failure_reason or "").startswith(("interrupted", "stopped gracefully")):
                out.append(j.id)
        return out


async def _sample_memory(state: dict, every: float = 2.0) -> None:
    while True:
        free = available_memory_mb()
        if free is not None:
            state["min_free_mb"] = free if state.get("min_free_mb") is None else min(state["min_free_mb"], free)
        await asyncio.sleep(every)


async def run_jobs(job_ids: list[int], *, chat: bool = True, resume: bool = False,
                   actions: dict[int, str] | None = None, credits_before: int = 0,
                   batch_limit: int | None = None) -> dict:
    """Run jobs. `actions` (job id -> "start" | "resume") lets one call mix fresh and resumed jobs.
    `credits_before` = credits this batch already used (for the batch budget when resuming);
    `batch_limit` lowers the batch budget (e.g. to what is left of the Phase 2 budget)."""
    s = get_settings()
    per_batch = min(s.max_credits_per_batch, batch_limit) if batch_limit is not None else s.max_credits_per_batch
    pw = PlaywrightChat(s)
    t0 = time.monotonic()
    mem: dict = {}
    sampler = asyncio.create_task(_sample_memory(mem))
    if chat:
        await pw.start()
    try:
        async with ScrapeOpsClient(s) as client:
            guard = BatchControl(MemoryGuard(s.min_free_memory_mb), client=client,
                                 per_brand=s.max_credits_per_brand, per_batch=per_batch,
                                 credits_before=credits_before, max_request_errors=s.max_consecutive_request_errors,
                                 estimate=s.brand_credit_estimate,
                                 # 3 in a row is meaningful with 20 brands in parallel; scale it with concurrency
                                 max_consecutive_failures=max(MAX_CONSECUTIVE_FAILURES, s.max_concurrent_crawls // 15))
            gate = AdaptiveBrandGate(s.max_concurrent_crawls, max(s.max_concurrent_crawls, s.brand_concurrency_max),
                                     s.brand_concurrency_min, reduce_below_mb=s.memory_reduce_mb,
                                     probe=available_memory_mb, failure_rate=client.recent_failure_rate)
            def runner(jid: int):
                act = (actions or {}).get(jid, "resume" if resume else "start")
                return (_resume_one if act == "resume" else _run_one)(client, pw, jid, gate, chat, guard)
            await asyncio.gather(*(runner(jid) for jid in job_ids))
            total = total_memory_mb()
            min_free = min(x for x in (mem.get("min_free_mb"), gate.min_free_mb) if x is not None) \
                if (mem.get("min_free_mb") is not None or gate.min_free_mb is not None) else None
            stats = {"jobs": len(job_ids), "resume": resume, "proxy_api_credits": client.total_credits_used,
                     "requests": len(client.request_log), "peak_concurrency": client.limiter.peak_active,
                     "final_concurrency_limit": client.limiter.limit,
                     "request_concurrency_limit": s.scrapeops_concurrency_max,
                     "brand_concurrency": s.max_concurrent_crawls,
                     "peak_brand_concurrency": gate.peak_active, "brand_concurrency_limit_peak": gate.peak_limit,
                     "brand_concurrency_final": gate.limit, "brand_concurrency_changes": gate.changes[-20:],
                     "browser_sessions": pw.max_parallel, "memory_stop": guard.guard.tripped_reason,
                     "min_free_memory_mb": min_free, "total_memory_mb": total,
                     "peak_memory_used_mb": (total - min_free) if (total and min_free is not None) else None,
                     "duration_seconds": round(time.monotonic() - t0, 1),
                     "stop_reason": guard.stop_reason, "budget_note": guard.budget_reason,
                     "deferred_brand_ids": guard.deferred, "consecutive_failures": guard.consecutive_failures,
                     "requests_failed": sum(1 for l in client.request_log if l.status_code not in (200, 404)),
                     "credits_by_type": _by_type(client.request_log),
                     "budget": {"per_brand": s.max_credits_per_brand, "per_batch": per_batch,
                                "batch_spent": guard.batch_spent(), "brand_estimate": guard.estimate,
                                "refused_requests": guard.batch_meter.refused},
                     "playwright_available": pw.available, "playwright_note": pw.unavailable_reason}
    finally:
        sampler.cancel()
        if chat:
            await pw.stop()
    log.info("batch finished: %s", stats)
    return stats


def _defer_job(job_id: int) -> int | None:
    """Remove a job that never started (no pages, no chat, no evidence) so its brand stays pending for
    the next batch. Returns the brand id, or None if the job had already started."""
    with SessionLocal() as db:
        job = db.get(CrawlJob, job_id)
        if job is None or job.status != "queued":
            return None
        if db.scalar(select(func.count()).select_from(CrawledPage).where(CrawledPage.crawl_job_id == job_id)):
            return None
        bid = job.brand_id
        db.delete(job)
        db.commit()
        return bid


def _stop_job(job_id: int, reason: str) -> None:
    with SessionLocal() as db:
        job = db.get(CrawlJob, job_id)
        job.status, job.failure_reason = "failed", reason
        job.finished_at = datetime.now(timezone.utc)
        db.commit()


def js_fallback_target(results: list, pw_available: bool | None, targets: list[tuple[str, int | None]]):
    """Page for the ~10-credit JS Scenario fallback, or None. It runs only when Playwright could not
    give an answer on the first chat page for a technical reason (or Playwright is unavailable); never
    after a CAPTCHA / bot check or sign-in wall, and never when a widget was already opened."""
    if not targets:
        return None
    if any(r.status in ("blocked", "auth_required", "opened") for r in results):
        return None
    if not pw_available:
        return targets[0]
    first = [r for r in results if getattr(r, "method", "playwright") == "playwright" and r.page_url == targets[0][0]]
    if first and all(r.status == "failed" and not (r.failure_reason or "").startswith("credit budget")
                     for r in first):
        return targets[0]
    return None


def _saved_html(db, job_id: int) -> dict:
    """normalized URL -> stored raw HTML (standard tier only, so the browser re-renders the original)."""
    rows = db.scalars(select(CrawledPage).where(CrawledPage.crawl_job_id == job_id, CrawledPage.content_quality == "ok",
                                                CrawledPage.fetch_tier == "standard",
                                                CrawledPage.html_path.is_not(None))).all()
    return {normalize_url(p.url): PROJECT_ROOT / p.html_path for p in rows}


async def _chat_stage(client: ScrapeOpsClient, pw: PlaywrightChat, job_id: int, out_dir, domain: str,
                      guard: MemoryGuard) -> tuple[int, int]:
    """Playwright on up to CHAT_PAGES_PER_BRAND pages (first load reuses the crawl's saved HTML), then the
    JS Scenario only as a fallback (see js_fallback_target). A CAPTCHA / bot check stops the chat stage
    for the brand: no residential retry, no second page, no fallback.

    Attempts already stored for this job (same method + page) are skipped, so a resumed job never
    repeats a chat interaction. Returns (playwright proxied requests, estimated playwright credits).
    """
    s = get_settings()
    pw_requests = pw_credits = 0
    with SessionLocal() as db:
        targets = [(p.url, p.depth) for p in ok_pages_for_chat(db, job_id, CHAT_PAGES_PER_BRAND)]
        prior = db.scalars(select(ChatInteraction).where(ChatInteraction.crawl_job_id == job_id)).all()
        done = {(i.method, i.page_url) for i in prior}
        js_done = any(i.method == "js_scenario" for i in prior)
        finished = any(i.status == "opened" and i.human_option_text for i in prior)
        # keep the page the interrupted run already chose as the first target
        first = next((i.page_url for i in sorted(prior, key=lambda i: i.id)), None)
        saved = _saved_html(db, job_id)
    if first and targets and targets[0][0] != first:
        with SessionLocal() as db:
            p = db.scalars(select(CrawledPage).where(CrawledPage.crawl_job_id == job_id,
                                                     CrawledPage.url == first)).first()
        if p:
            targets = [(p.url, p.depth)] + [t for t in targets if t[0] != first][:CHAT_PAGES_PER_BRAND - 1]
    if not targets:
        with SessionLocal() as db:
            job = db.get(CrawlJob, job_id)
            job.interaction_status = "not_attempted"
            db.commit()
        return 0, 0
    if finished or any(i.status == "blocked" for i in prior):
        return 0, 0                       # done, or an access restriction was already recorded
    results: list = list(prior)
    for i, (url, depth) in enumerate(targets):
        if not guard.ok():
            log.warning("job %s: %s", job_id, guard.tripped_reason)
            break
        if ("playwright", url) in done:
            continue
        res = await pw.interact(url, depth, out_dir, f"p{i}", client=client, domain=domain, saved_html=saved)
        pw_requests += res.proxied_requests
        if res.credits_estimated:  # hybrid-mode credits are already in the request log
            pw_credits += res.credits
        if res.status == "not_attempted" and not getattr(pw, "available", True):
            results.append(res)
            break                         # Playwright unavailable: nothing to persist per page
        with SessionLocal() as db:
            persist_chat(db, job_id, res, depth, rel)
        results.append(res)
        if res.status == "blocked":
            break                         # CAPTCHA / bot check: recorded, not retried
        if res.status == "opened" and res.human_option_text:
            break
        if (res.failure_reason or "").startswith("credit budget"):
            break
    tgt = js_fallback_target(results, getattr(pw, "available", True), targets) if s.chat_js_fallback and not js_done else None
    if tgt and guard.ok():
        try:
            js = await run_js_scenario(client, tgt[0])
        except ScrapeOpsError as exc:
            js = None
            log.warning("js_scenario error for %s: %s", tgt[0], exc)
        if js is not None:
            with SessionLocal() as db:
                persist_chat(db, job_id, js, tgt[1], rel)
    return pw_requests, pw_credits


def _by_type(logs: list) -> dict[str, int]:
    out: dict[str, int] = {}
    for l in logs:
        t = getattr(l, "request_type", None) or "unknown"
        out[t] = out.get(t, 0) + (l.credits_used or 0)
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def _breakdown(meter: CreditMeter, crawler: BrandCrawler | None = None, stage: str = "finished",
               previous: dict | None = None) -> dict:
    prev_types = (previous or {}).get("by_type") or {}
    by_type = dict(prev_types) if (previous or {}).get("stage") == "finished" else {}
    for k, v in meter.by_type.items():
        by_type[k] = by_type.get(k, 0) + v
    return {"stage": stage, "by_type": by_type, "spent": meter.spent, "budget": meter.limit,
            "budget_reached": bool(meter.refused) or bool(crawler and crawler.budget_hit),
            "refused_requests": meter.refused,
            "stop_reason": crawler.stop_reason if crawler else (previous or {}).get("stop_reason")}


def _brand_logs(client: ScrapeOpsClient, meter: CreditMeter) -> list:
    """Requests made under this brand's credit meter (all hosts, all stages)."""
    return [l for l in client.request_log if l.brand == meter.name]


def _log_rows(logs: list) -> list[dict]:
    return [{k: (v if k != "params" else {pk: pv[:300] for pk, pv in v.items()}) for k, v in l.__dict__.items()}
            for l in logs]


def _final_status(job: CrawlJob, fatal: str | None, access_stop: bool = False, chat: bool = True) -> None:
    if fatal:
        job.status, job.failure_reason = "failed", fatal
    elif job.page_crawl_status == "failed":
        # stopped by robots.txt / a bot check on the homepage: finished (blocked), not a crawler failure
        job.status = "partial" if access_stop else "failed"
    elif job.page_crawl_status == "partial" or job.interaction_status in (None, "failed", "blocked") \
            or (chat and job.interaction_status == "not_attempted"):
        job.status = "partial"
    else:
        job.status = "completed"


async def _run_one(client: ScrapeOpsClient, pw: PlaywrightChat, job_id: int, brand_sem,
                   chat: bool, guard: MemoryGuard) -> None:
    async with brand_sem:
        if not guard.ok():
            _stop_job(job_id, guard.tripped_reason)
            return
        # The batch budget may be fully committed to running brands: wait for one of them to finish
        # (their unused share is released) instead of refusing the brand.
        while hasattr(guard, "affordable") and not guard.affordable() and guard.inflight > 0 and guard.ok():
            await asyncio.sleep(0.5)
        if not guard.ok():
            _stop_job(job_id, guard.tripped_reason)
            return
        if hasattr(guard, "can_start") and not guard.can_start():
            bid = _defer_job(job_id)
            if bid is not None:
                guard.deferred.append(bid)
            else:
                _stop_job(job_id, "stopped gracefully: " + (guard.budget_reason or "batch credit budget reached"))
            return
        meter = CreditMeter(f"job{job_id}", get_settings().max_credits_per_brand)
        if hasattr(guard, "start"):
            guard.start(meter)          # registered before the first await: admission stays exact
        try:
            await _run_one_inner(client, pw, job_id, chat, guard, meter)
        finally:
            if hasattr(guard, "finish"):
                guard.finish(meter)


async def _run_one_inner(client: ScrapeOpsClient, pw: PlaywrightChat, job_id: int, chat: bool, guard,
                         meter: CreditMeter | None = None) -> None:
        s = get_settings()
        with SessionLocal() as db:
            job = db.get(CrawlJob, job_id)
            brand = db.get(Brand, job.brand_id)
            job.status, job.started_at, job.failure_reason = "running", datetime.now(timezone.utc), None
            db.commit()
            db.expunge(brand)
        meter = meter or CreditMeter(f"job{job_id}", s.max_credits_per_brand)
        meter.name = f"{brand.name}#job{job_id}"
        brand_meter.set(meter)            # this task's context only (each brand runs in its own task)
        crawler = BrandCrawler(client, brand, job_id)
        fatal: str | None = None
        try:
            await crawler.run()
        except ScrapeOpsError as exc:
            fatal = str(exc)
        except Exception as exc:  # keep other brands running
            fatal = redact(f"{type(exc).__name__}: {exc}")[:500]
            log.exception("crawl failed for %s", brand.name)
        with SessionLocal() as db:
            crawler.persist(db)
            job = db.get(CrawlJob, job_id)          # incremental credit record after the page crawl
            job.credits_used = meter.spent
            job.credit_breakdown = _breakdown(meter, crawler, stage="page_crawl")
            db.commit()
        crawler.release()  # HTML is on disk; drop it from memory

        pw_requests = pw_credits = 0
        if chat and fatal is None and crawler.stop_reason is None:
            pw_requests, pw_credits = await _chat_stage(client, pw, job_id, crawler.out_dir, brand.domain, guard)
        if guard.tripped_reason and fatal is None:
            fatal = guard.tripped_reason

        logs = _brand_logs(client, meter)
        with SessionLocal() as db:
            job = db.get(CrawlJob, job_id)
            job.request_log = _log_rows(logs)
            job.requests_ok = sum(1 for l in logs if l.status_code in (200, 404))
            job.requests_failed = sum(1 for l in logs if l.status_code not in (200, 404))
            job.credits_used = sum(l.credits_used for l in logs)
            job.credit_breakdown = _breakdown(meter, crawler)
            job.playwright_requests, job.playwright_credits_estimated = pw_requests, pw_credits
            summarize(db, job)
            job.finished_at = datetime.now(timezone.utc)
            if crawler.stop_reason and not fatal:
                job.failure_reason = crawler.stop_reason
            _final_status(job, fatal, access_stop=crawler.stop_reason is not None, chat=chat)
            db.commit()
            outcome = fatal or (f"page crawl failed: {job.failure_reason or 'no usable pages'}"
                                if job.status == "failed" else None)
            log.info("%s: status=%s pages=%s credits=%s chat=%s", brand.name, job.status, job.pages_crawled,
                     job.credits_used, job.interaction_status)
        if hasattr(guard, "record"):
            guard.record(outcome)


async def _resume_one(client: ScrapeOpsClient, pw: PlaywrightChat, job_id: int, brand_sem,
                      chat: bool, guard: MemoryGuard) -> None:
    async with brand_sem:
        if not guard.ok():
            log.warning("job %s not resumed: %s", job_id, guard.tripped_reason)
            return  # leave the stored job untouched
        with SessionLocal() as db:
            job = db.get(CrawlJob, job_id)
            brand = db.get(Brand, job.brand_id)
            db.expunge(brand)
            pages = db.scalars(select(CrawledPage).where(CrawledPage.crawl_job_id == job_id)).all()
            page_ok = sum(1 for p in pages if p.http_status in (200, 404))
            page_failed = len(pages) - page_ok
            page_credits = sum(p.credits_used or 0 for p in pages)
            prior_chat_credits = sum((i.credits_used or 0) for i in db.scalars(
                select(ChatInteraction).where(ChatInteraction.crawl_job_id == job_id)))
            previous = job.credit_breakdown
            job.status = "running"
            db.commit()
        # The brand's cap includes what it already spent before the interruption.
        meter = CreditMeter(f"{brand.name}#job{job_id}", get_settings().max_credits_per_brand)
        meter.spent = page_credits + prior_chat_credits
        brand_meter.set(meter)
        if hasattr(guard, "start"):
            guard.start(meter)
        out_dir = BrandCrawler(client, brand, job_id).out_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        pw_requests = pw_credits = 0
        fatal: str | None = None
        try:
            if chat:
                pw_requests, pw_credits = await _chat_stage(client, pw, job_id, out_dir, brand.domain, guard)
        except Exception as exc:
            fatal = redact(f"{type(exc).__name__}: {exc}")[:500]
            log.exception("resume failed for %s", brand.name)
        if guard.tripped_reason and fatal is None:
            fatal = guard.tripped_reason

        logs = _brand_logs(client, meter)
        with SessionLocal() as db:
            job = db.get(CrawlJob, job_id)
            job.credit_breakdown = {**_breakdown(meter, None, previous=previous), "resumed": True}
            job.request_log = [{"note": RESUME_NOTE}] + _log_rows(logs)
            job.requests_ok = page_ok + sum(1 for l in logs if l.status_code in (200, 404))
            job.requests_failed = page_failed + sum(1 for l in logs if l.status_code not in (200, 404))
            job.credits_used = page_credits + prior_chat_credits + sum(l.credits_used for l in logs)
            job.playwright_requests = (job.playwright_requests or 0) + pw_requests
            job.playwright_credits_estimated = (job.playwright_credits_estimated or 0) + pw_credits
            job.failure_reason = None
            summarize(db, job)
            job.finished_at = datetime.now(timezone.utc)
            _final_status(job, fatal, chat=chat)
            db.commit()
            log.info("%s (resumed job %s): status=%s pages=%s credits=%s chat=%s", brand.name, job_id, job.status,
                     job.pages_crawled, job.credits_used, job.interaction_status)
        if hasattr(guard, "finish"):
            guard.finish(meter)
        if hasattr(guard, "record"):
            guard.record(fatal)


async def _account_usage(client_settings) -> dict | None:
    """Free ScrapeOps account-usage call (no proxy credits); None if unavailable."""
    try:
        async with ScrapeOpsClient(client_settings) as c:
            return await c.get_account_usage()
    except Exception as exc:  # never fatal; usage is only a cross-check
        log.info("account usage unavailable: %s", type(exc).__name__)
        return None


async def run_research_batch(size: int | None = None, *, chat: bool = True, validate: bool = True,
                             brand_ids: list[int] | None = None, batch_limit: int | None = None) -> dict:
    """Phase 2: pick the next eligible master-list brands (RESEARCH_BATCH_SIZE, never Phase 1 or already
    crawled), validate their websites, register a research batch and run it with the standard limits.
    Brands the batch budget could not afford are deferred: removed from this batch, still pending."""
    from app.db.models import ResearchBatch
    from app.research import BatchLock, check_batch_size, incomplete_batches, select_next_batch, sync_statuses
    size = check_batch_size(size or get_settings().research_batch_size)
    with BatchLock():
        with SessionLocal() as db:
            pending = incomplete_batches(db)
            if pending:
                raise RuntimeError(f"incomplete batch(es) {pending}: resume them first (--resume <batch_id>)")
            if brand_ids:
                brands = db.scalars(select(Brand).where(Brand.id.in_(brand_ids), Brand.phase == 2)).all()
                if len(brands) != len(set(brand_ids)):
                    raise ValueError("only Phase 2 master-list brands can be batched")
            else:
                brands = await select_next_batch(db, size, validate=validate)
            if not brands:
                return {"batch_id": None, "note": "no eligible brands left"}
            ids = [b.id for b in brands][:size]
            number = (db.scalar(select(func.max(ResearchBatch.batch_number))) or 0) + 1
        batch, job_ids = create_jobs(ids, batch_id=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-")
                                     + f"b{number:03d}")
        s = get_settings()
        with SessionLocal() as db:
            rb = ResearchBatch(batch_id=batch, batch_number=number, phase=2, brand_ids=ids, status="running",
                               started_at=datetime.now(timezone.utc))
            db.add(rb)
            db.commit()
        usage_before = await _account_usage(s)
        stats: dict = {}
        try:
            stats = await run_jobs(job_ids, chat=chat, batch_limit=batch_limit)
        finally:
            usage_after = await _account_usage(s)
            with SessionLocal() as db:
                rb = db.scalar(select(ResearchBatch).where(ResearchBatch.batch_id == batch))
                rb.finished_at = datetime.now(timezone.utc)
                rb.status = "stopped" if (not stats or stats.get("stop_reason")) else "finished"
                rb.stop_reason = (stats or {}).get("stop_reason") or (None if stats else "runner exited early")
                rb.run_stats = {**stats, "account_usage_before": usage_before, "account_usage_after": usage_after}
                deferred = set((stats or {}).get("deferred_brand_ids") or [])
                if deferred:
                    rb.brand_ids = [i for i in ids if i not in deferred]
                db.commit()
                sync_statuses(db, ids)
    return {"batch_id": batch, "batch_number": number, "brand_ids": [i for i in ids if i not in
                                                                     set(stats.get("deferred_brand_ids") or [])],
            **stats}


async def resume_research_batch(batch_id: str, *, chat: bool = True) -> dict:
    """Finish an incomplete batch: finished brands are skipped, interrupted ones reuse saved pages and
    chat attempts, never-started ones run fresh under their original job ids."""
    from app.db.models import ResearchBatch
    from app.research import BatchLock, job_credits, plan_resume, sync_statuses
    with BatchLock():
        with SessionLocal() as db:
            rb = db.scalar(select(ResearchBatch).where(ResearchBatch.batch_id == batch_id))
            if rb is None:
                raise ValueError(f"unknown batch {batch_id}")
            plan = {j: a for j, a in plan_resume(db, batch_id).items() if a != "skip"}
            brand_ids = rb.brand_ids or []
            spent = sum(job_credits(j) for j in db.scalars(select(CrawlJob).where(CrawlJob.batch_id == batch_id)))
        if not plan:
            return {"batch_id": batch_id, "note": "nothing to resume", "jobs": 0}
        stats = await run_jobs(list(plan), chat=chat, actions=plan, credits_before=spent)
        with SessionLocal() as db:
            rb = db.scalar(select(ResearchBatch).where(ResearchBatch.batch_id == batch_id))
            deferred = set(stats.get("deferred_brand_ids") or [])
            if deferred:
                rb.brand_ids = [i for i in (rb.brand_ids or []) if i not in deferred]
            rb.finished_at = datetime.now(timezone.utc)
            rb.status = "stopped" if stats.get("stop_reason") else "finished"
            rb.stop_reason = stats.get("stop_reason")
            rb.run_stats = {**(rb.run_stats or {}), "resume": {"plan": {str(k): v for k, v in plan.items()}, **stats}}
            db.commit()
            sync_statuses(db, brand_ids)
    return {"batch_id": batch_id, "plan": plan, **stats}


async def run_batch(brand_ids: list[int] | None = None, *, chat: bool = True) -> tuple[str, dict]:
    batch, job_ids = create_jobs(brand_ids)
    stats = await run_jobs(job_ids, chat=chat)
    return batch, stats


async def resume_batch(brand_ids: list[int] | None = None, *, chat: bool = True) -> tuple[list[int], dict]:
    job_ids = resumable_job_ids(brand_ids)
    if not job_ids:
        return [], {"jobs": 0, "resume": True, "note": "no interrupted jobs to resume"}
    stats = await run_jobs(job_ids, chat=chat, resume=True)
    return job_ids, stats


# ====================================================================== sequential auto-runner
def health_problem(settings=None) -> str | None:
    """None when the database and the API answer; otherwise a short reason."""
    import httpx
    from sqlalchemy import text
    s = settings or get_settings()
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
    except Exception as exc:
        return f"database unavailable ({type(exc).__name__})"
    if s.api_health_url:
        try:
            r = httpx.get(s.api_health_url, timeout=10.0)
            if r.status_code != 200:
                return f"API health returned HTTP {r.status_code}"
        except httpx.HTTPError as exc:
            return f"API unreachable ({type(exc).__name__})"
    return None


async def run_auto(max_batches: int | None = None, *, chat: bool = True, report: bool = True) -> dict:
    """Run batches (RESEARCH_BATCH_SIZE brands) one after another (never overlapping) until a stop condition:
    Phase 2 credit budget, a batch stop (memory, repeated failures, ScrapeOps errors, batch budget),
    unhealthy database/API, a data-integrity problem, or no eligible brands left.
    An incomplete batch is resumed (never re-crawled) before a new one starts."""
    from app.research import BatchLock, eligible_query, incomplete_batches, phase2_credits, verify_integrity
    s = get_settings()
    history: list[dict] = []
    stop: str | None = None
    with BatchLock():
        while True:
            if max_batches is not None and len([h for h in history if h.get("kind") == "batch"]) >= max_batches:
                stop = f"max batches for this run reached ({max_batches})"
                break
            problem = health_problem(s)
            if problem:
                stop = f"unhealthy: {problem}"
                break
            with SessionLocal() as db:
                pending = incomplete_batches(db)
            if pending:
                if any(h.get("batch_id") == pending[0] and h.get("kind") == "resume" for h in history):
                    stop = f"batch {pending[0]} still incomplete after a resume attempt"
                    break
                out = await resume_research_batch(pending[0], chat=chat)
                history.append({"kind": "resume", "batch_id": pending[0], "stop_reason": out.get("stop_reason"),
                                "credits": out.get("proxy_api_credits")})
                if out.get("stop_reason"):
                    stop = out["stop_reason"]
                    break
                continue
            with SessionLocal() as db:
                spent = phase2_credits(db)
                left = len(db.scalars(eligible_query()).all())
            if left == 0:
                stop = "no eligible brands left"
                break
            left_credits = s.phase2_credit_budget - spent
            if left_credits < s.max_credits_per_brand:
                stop = (f"Phase 2 credit budget reached ({spent} of {s.phase2_credit_budget} credits used; "
                        f"a brand may need up to {s.max_credits_per_brand})")
                break
            # the last batch is capped at what is left of the Phase 2 budget (hard, per request)
            out = await run_research_batch(chat=chat, batch_limit=left_credits)
            entry = {"kind": "batch", "batch_id": out.get("batch_id"), "brands": len(out.get("brand_ids") or []),
                     "credits": out.get("proxy_api_credits"), "requests": out.get("requests"),
                     "requests_failed": out.get("requests_failed"), "duration_seconds": out.get("duration_seconds"),
                     "peak_request_concurrency": out.get("peak_concurrency"),
                     "peak_brand_concurrency": out.get("peak_brand_concurrency"),
                     "peak_memory_used_mb": out.get("peak_memory_used_mb"),
                     "min_free_memory_mb": out.get("min_free_memory_mb"),
                     "deferred": len(out.get("deferred_brand_ids") or []), "stop_reason": out.get("stop_reason")}
            history.append(entry)
            with SessionLocal() as db:
                issues = verify_integrity(db)
            if report:
                try:
                    from scripts.progress_report import write_report
                    write_report()
                except Exception as exc:  # the report must never stop research silently
                    log.warning("progress report not written: %s", type(exc).__name__)
            log.info("auto-run: %s", entry)
            if issues:
                stop = "integrity check failed: " + "; ".join(issues)[:500]
                break
            if out.get("stop_reason"):
                stop = out["stop_reason"]
                break
            if not out.get("batch_id"):
                stop = out.get("note") or "no batch started"
                break
            req, bad = out.get("requests") or 0, out.get("requests_failed") or 0
            if req >= 20 and bad / req > 0.5:
                stop = f"repeated ScrapeOps errors ({bad} of {req} requests failed in the last batch)"
                break
    log.info("auto-run stopped: %s", stop)
    return {"stop_reason": stop, "runs": history}
