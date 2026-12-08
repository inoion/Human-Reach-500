"""REST API for the dashboard."""
from __future__ import annotations

import asyncio
import csv
import io
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, HttpUrl
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.analysis.review import DEPARTMENT, GENERAL, SUPPORT_CLASSES
from app.crawler.brands import domain_of
from app.db.models import (Brand, ChatInteraction, CrawledPage, CrawlJob, Evidence, ResearchBatch, ScoreHistory,
                           SupportChannel)
from app.db.session import get_db
from app.pipeline import MAX_BATCH_SIZE, create_jobs, run_jobs
from app import public as pub
from app.public import deny_in_public, is_public, mask_deep, safe_cell
from app.research import batch_summary, master_rows, progress, research_status

log = logging.getLogger("humanreach.api")
router = APIRouter(prefix="/api")
_running: dict[str, asyncio.Task] = {}


# ------------------------------------------------------------------ serializers
def _score(db: Session, job: CrawlJob | None) -> dict | None:
    if job is None:
        return None
    sh = db.scalar(select(ScoreHistory).where(ScoreHistory.crawl_job_id == job.id)
                   .order_by(ScoreHistory.id.desc()))
    if sh is None:
        return None
    d = {"total": sh.total_score, "provisional": sh.provisional, "version": sh.scoring_version,
         "breakdown": sh.breakdown, "missing_evidence": sh.missing_evidence}
    # Derived for presentation only; the stored score is unchanged.
    d["assessable_points"] = pub.assessable_points(d)
    d["pct_of_assessable"] = pub.pct_of_assessable(d)
    return d


def _score_versions(db: Session, job: CrawlJob) -> list[dict]:
    return [{"version": sh.scoring_version, "total": sh.total_score, "provisional": sh.provisional,
             "unscored_points": (sh.breakdown or {}).get("unscored_points"),
             **{k: ((sh.breakdown or {}).get(k) or {}).get("points") for k in ("phone", "human", "chat", "disclosure")}}
            for sh in db.scalars(select(ScoreHistory).where(ScoreHistory.crawl_job_id == job.id)
                                 .order_by(ScoreHistory.id))]


JOB_FIELDS = ["id", "brand_id", "batch_id", "status", "page_crawl_status", "interaction_status", "pages_crawled",
              "credits_used", "playwright_requests", "playwright_credits_estimated", "requests_ok",
              "requests_failed", "failure_reason", "robots_note", "phone_number", "phone_visible", "phone_clicks",
              "phone_source_url", "chat_detected", "chat_provider", "chat_clicks", "human_option_detected",
              "human_option_verified", "human_option_source", "human_option_text", "human_option_clicks",
              "ai_disclosure_detected", "ai_disclosure_text", "support_page_urls", "contact_page_urls",
              "phone_classification", "phone_department", "ai_assistant_status", "ai_assistant_name",
              "human_option_status", "limitations", "review_notes"]


def job_dict(db: Session, job: CrawlJob, *, brand: Brand | None = None) -> dict[str, Any]:
    d = {f: getattr(job, f) for f in JOB_FIELDS}
    d["started_at"] = job.started_at.isoformat() if job.started_at else None
    d["finished_at"] = job.finished_at.isoformat() if job.finished_at else None
    d["score"] = _score(db, job)
    if brand is not None:
        d["brand_name"] = brand.name
    return d


def brand_dict(b: Brand) -> dict[str, Any]:
    return {"id": b.id, "name": b.name, "industry": b.industry, "website": b.website, "domain": b.domain,
            "homepage_url": b.homepage_url, "active": b.active, "brand_key": b.brand_key,
            "industry_group": b.industry_group, "master_rank": b.master_rank, "phase": b.phase,
            "research_status": b.research_status, "crawl_status": b.crawl_status}


def researched_brands(db: Session):
    """Brands with at least one crawl job: the comparison set (master-list brands not yet crawled are
    listed by /api/master instead)."""
    crawled = select(CrawlJob.brand_id).distinct()
    return db.scalars(select(Brand).where(Brand.id.in_(crawled)).order_by(Brand.name)).all()


def latest_job(db: Session, brand_id: int, finished_only: bool = False) -> CrawlJob | None:
    q = select(CrawlJob).where(CrawlJob.brand_id == brand_id)
    if finished_only:
        q = q.where(CrawlJob.status.in_(["completed", "partial", "failed"]))
    return db.scalar(q.order_by(CrawlJob.id.desc()))


# ------------------------------------------------------------------ brands
class BrandIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    industry: str | None = Field(default=None, max_length=100)
    website: HttpUrl


@router.post("/brands", status_code=201, dependencies=[Depends(deny_in_public)])
def create_brand(body: BrandIn, db: Session = Depends(get_db)) -> dict:
    url = str(body.website)
    dom = domain_of(url)
    if db.scalar(select(Brand).where((Brand.name == body.name) | (Brand.domain == dom))):
        raise HTTPException(409, "brand with this name or domain already exists")
    b = Brand(name=body.name, industry=body.industry, website=url, domain=dom, homepage_url=url)
    db.add(b)
    db.commit()
    return brand_dict(b)


@router.get("/brands")
def list_brands(request: Request, db: Session = Depends(get_db)) -> list[dict]:
    out = []
    for b in researched_brands(db):
        job = latest_job(db, b.id, finished_only=True)
        running = latest_job(db, b.id)
        d = brand_dict(b)
        d["latest"] = job_dict(db, job) if job else None
        d["in_progress"] = bool(running and running.status in ("queued", "running"))
        out.append(d)
    if is_public(request):
        return [pub.public_brand(d) for d in out]
    return mask_deep(out)


HUMAN_LABEL = {"verified_in_chat": "Verified in chat", "stated_on_page": "Stated on page",
               "not_found_in_inspected": "Not found within inspected content", "not_verified": "Not verified"}
PHONE_LABEL = {"general_support": "General customer support", "department_support": "Department-specific support",
               "sales": "Sales or ordering", "legal_corporate": "Legal or corporate contact",
               "not_verified": "Not verified"}
AI_LABEL = {"observed_in_chat": "Yes - observed in chat", "mentioned_on_page": "Mentioned on page only",
            "not_observed": "None observed", "not_verified": "Not verified"}

EXPORT_COLS = [
    "brand", "brand_key", "industry_group", "phase", "batch_id", "research_status", "industry", "website", "crawl_job_id", "crawl_status", "overall_score", "score_version",
    "provisional", "assessable_points", "unscored_points", "score_phone", "score_human", "score_chat",
    "score_disclosure", "previous_score_v1", "phone_number", "phone_classification", "phone_department",
    "phone_counts_as_support", "phone_source_url", "phone_clicks", "chat_detected", "chat_provider",
    "chat_status", "chat_clicks", "ai_assistant", "ai_assistant_name", "ai_disclosure_text",
    "human_option_status", "human_option_text", "human_option_clicks", "captcha_limitation", "robots_limitation",
    "sign_in_limitation", "missing_evidence", "review_notes", "screenshot_paths", "evidence_source_urls",
    "pages_crawled", "credits_used",
]


def export_rows(db: Session, scope: str = "researched", batch_id: str | None = None) -> list[dict]:
    """scope: researched (every crawled brand), completed (research status completed only)."""
    rows = []
    brands = researched_brands(db)
    if batch_id:
        in_batch = set(db.scalars(select(CrawlJob.brand_id).where(CrawlJob.batch_id == batch_id)))
        brands = [b for b in brands if b.id in in_batch]
    for b in brands:
        j = latest_job(db, b.id, finished_only=True)
        if j is None and batch_id:
            j = latest_job(db, b.id)
        rstatus = research_status(j, bool(j and db.scalar(select(ScoreHistory.id).where(
            ScoreHistory.crawl_job_id == j.id, ScoreHistory.scoring_version == "v2"))))
        if scope == "completed" and rstatus != "completed":
            continue
        r = dict.fromkeys(EXPORT_COLS, "")
        r.update(brand=b.name, brand_key=b.brand_key or "", industry_group=b.industry_group or "",
                 phase=b.phase or "", batch_id=(j.batch_id if j else "") or "", research_status=rstatus,
                 industry=b.industry or "", website=b.website)
        if j is None:
            rows.append(r)
            continue
        sc = _score(db, j) or {}
        bd = sc.get("breakdown") or {}
        v1 = next((v for v in _score_versions(db, j) if v["version"] == "v1"), None)
        chats = db.scalars(select(ChatInteraction).where(ChatInteraction.crawl_job_id == j.id)).all()
        shots = [p for c in chats if c.screenshots and not c.excluded_reason for p in c.screenshots]
        ev_urls = sorted({e.source_url for e in db.scalars(select(Evidence).where(Evidence.crawl_job_id == j.id))})
        lim = j.limitations or []
        lim_of = lambda t: " | ".join(l["detail"] for l in lim if l["type"] == t)  # noqa: E731
        nz = lambda v: "" if v is None else v  # noqa: E731
        yn = lambda v: "Not verified" if v is None else ("Yes" if v else "No")  # noqa: E731
        r.update(
            crawl_job_id=j.id, crawl_status=j.status, overall_score=nz(sc.get("total")),
            score_version=nz(sc.get("version")), provisional="Yes" if sc.get("provisional") else "No",
            assessable_points=nz(bd.get("assessable_points")), unscored_points=nz(bd.get("unscored_points")),
            score_phone=nz((bd.get("phone") or {}).get("points")), score_human=nz((bd.get("human") or {}).get("points")),
            score_chat=nz((bd.get("chat") or {}).get("points")),
            score_disclosure=nz((bd.get("disclosure") or {}).get("points")),
            previous_score_v1=nz(v1 and v1["total"]),
            phone_number=nz(j.phone_number),
            phone_classification=PHONE_LABEL.get(j.phone_classification, "None found" if j.phone_visible is False
                                                 else "Not verified"),
            phone_department=nz(j.phone_department),
            phone_counts_as_support="Yes" if j.phone_classification in SUPPORT_CLASSES else "No",
            phone_source_url=nz(j.phone_source_url),
            phone_clicks=nz(j.phone_clicks) if j.phone_classification in SUPPORT_CLASSES else "",
            chat_detected=yn(j.chat_detected), chat_provider=nz(j.chat_provider), chat_status=nz(j.interaction_status),
            chat_clicks=nz(j.chat_clicks),
            ai_assistant=AI_LABEL.get(j.ai_assistant_status, "Not verified"), ai_assistant_name=nz(j.ai_assistant_name),
            ai_disclosure_text=nz(j.ai_disclosure_text) if j.ai_assistant_status == "observed_in_chat" else "",
            human_option_status=HUMAN_LABEL.get(j.human_option_status, "Not verified"),
            human_option_text=nz(j.human_option_text), human_option_clicks=nz(j.human_option_clicks),
            captcha_limitation=lim_of("captcha"), robots_limitation=lim_of("robots"), sign_in_limitation=lim_of("sign_in"),
            missing_evidence=" | ".join(sc.get("missing_evidence") or []),
            review_notes=" | ".join(j.review_notes or []),
            screenshot_paths=" ".join(shots), evidence_source_urls=" ".join(ev_urls),
            pages_crawled=j.pages_crawled, credits_used=j.credits_used,
        )
        rows.append(r)
    return rows


MASTER_COLS = ["master_rank", "brand_key", "name", "industry_group", "industry", "website", "homepage_url", "phase",
               "research_status", "crawl_status", "batch_id", "website_check", "score", "provisional",
               "credits_used", "crawled_at"]


def _csv(rows: list[dict], cols: list[str], filename: str) -> StreamingResponse:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    # Formula-injection guard on every text cell (= + - @ tab CR); the stored data is unchanged.
    w.writerows([{k: ("" if v is None else safe_cell(v)) for k, v in r.items()} for r in rows])
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f"attachment; filename={filename}"})


@router.get("/brands/export")
def export_csv(request: Request, scope: str = "researched", batch: str | None = None,
               db: Session = Depends(get_db)) -> StreamingResponse:
    """scope=researched (default: every crawled brand) | completed | master (all 500 with research status);
    batch=<batch_id> limits the result rows to one batch. In public read-only mode only the sanitized public CSV
    (all 500 brands, public columns) is served."""
    if is_public(request):
        if batch:
            raise HTTPException(403, "batch exports are not available in the public read-only API")
        rows = pub.public_csv_rows(master_rows(db), export_rows(db, "researched", None))
        return _csv(rows, pub.PUBLIC_CSV_COLS, "humanreach500_public.csv")
    if scope == "master":
        return _csv(master_rows(db), MASTER_COLS, "humanreach_master_list.csv")
    if scope not in ("researched", "completed"):
        raise HTTPException(400, "scope must be researched, completed or master")
    if batch and not db.scalar(select(ResearchBatch).where(ResearchBatch.batch_id == batch)):
        raise HTTPException(404, "batch not found")
    name = f"humanreach_batch_{batch}.csv" if batch else f"humanreach_{scope}.csv"
    return _csv(export_rows(db, scope, batch), EXPORT_COLS, name)


# ------------------------------------------------------------------ Phase 2 progress
@router.get("/progress")
def research_progress(request: Request, db: Session = Depends(get_db)) -> dict:
    p = progress(db)
    return pub.pick(p, pub.PUBLIC_PROGRESS_FIELDS) if is_public(request) else p


@router.get("/batches", dependencies=[Depends(deny_in_public)])
def list_batches(db: Session = Depends(get_db)) -> list[dict]:
    brands = {b.id: b for b in db.scalars(select(Brand))}
    return [batch_summary(db, rb, brands)
            for rb in db.scalars(select(ResearchBatch).order_by(ResearchBatch.batch_number.desc(), ResearchBatch.id.desc()))]


@router.get("/batches/{batch_id}", dependencies=[Depends(deny_in_public)])
def get_batch(batch_id: str, db: Session = Depends(get_db)) -> dict:
    rb = db.scalar(select(ResearchBatch).where(ResearchBatch.batch_id == batch_id))
    if rb is None:
        raise HTTPException(404, "batch not found")
    return batch_summary(db, rb)


@router.get("/master")
def master_list(request: Request, status: str | None = None, industry: str | None = None,
                db: Session = Depends(get_db)) -> list[dict]:
    rows = master_rows(db)
    if status:
        rows = [r for r in rows if r["research_status"] == status]
    if industry:
        rows = [r for r in rows if r["industry_group"] == industry]
    return [pub.public_master_row(r) for r in rows] if is_public(request) else rows


@router.get("/brands/{brand_id}")
def get_brand(brand_id: int, request: Request, db: Session = Depends(get_db)) -> dict:
    b = db.get(Brand, brand_id)
    if b is None:
        raise HTTPException(404, "brand not found")
    jobs = db.scalars(select(CrawlJob).where(CrawlJob.brand_id == b.id).order_by(CrawlJob.id.desc())).all()
    latest = next((j for j in jobs if j.status in ("completed", "partial", "failed")), None)
    d = {**brand_dict(b),
         "latest": crawl_detail(db, latest) if latest else None,
         "history": [job_dict(db, j) for j in jobs]}
    # E-mail addresses in evidence snippets, channels and quoted text are masked before the dashboard shows them.
    return pub.public_brand_detail(d) if is_public(request) else mask_deep(d)


# ------------------------------------------------------------------ crawls
def crawl_detail(db: Session, j: CrawlJob) -> dict:
    d = job_dict(db, j, brand=db.get(Brand, j.brand_id))
    d["score_versions"] = _score_versions(db, j)
    d["pages"] = [{
        "id": p.id, "url": p.url, "page_type": p.page_type, "depth": p.depth, "discovered_via": p.discovered_via,
        "parent_url": p.parent_url, "link_text": p.link_text, "http_status": p.http_status,
        "content_quality": p.content_quality, "fetch_tier": p.fetch_tier, "title": p.title,
        "credits_used": p.credits_used, "error": p.error, "html_path": p.html_path,
        "fetched_at": p.fetched_at.isoformat() if p.fetched_at else None,
    } for p in db.scalars(select(CrawledPage).where(CrawledPage.crawl_job_id == j.id)
                          .order_by(CrawledPage.depth.nulls_last(), CrawledPage.id))]
    d["channels"] = [{"type": c.channel_type, "value": c.value, "label": c.label, "source_url": c.source_url,
                      "clicks_from_homepage": c.clicks_from_homepage, "confidence": c.confidence}
                     for c in db.scalars(select(SupportChannel).where(SupportChannel.crawl_job_id == j.id))]
    d["chat_interactions"] = [{
        "id": c.id, "page_url": c.page_url, "method": c.method, "status": c.status, "provider": c.provider,
        "detection_method": c.detection_method, "launcher": c.launcher_selector, "page_depth": c.page_depth,
        "widget_clicks": c.widget_clicks, "clicks_to_human": c.clicks_to_human, "steps": c.steps,
        "visible_options": c.visible_options, "human_option_text": c.human_option_text,
        "ai_disclosure_text": c.ai_disclosure_text, "screenshots": c.screenshots, "credits_used": c.credits_used,
        "failure_reason": c.failure_reason, "excluded_reason": c.excluded_reason,
    } for c in db.scalars(select(ChatInteraction).where(ChatInteraction.crawl_job_id == j.id)
                          .order_by(ChatInteraction.id))]
    d["evidence"] = [{"finding": e.finding, "type": e.evidence_type, "source_url": e.source_url,
                      "snippet": e.snippet, "file_path": e.file_path,
                      "captured_at": e.captured_at.isoformat() if e.captured_at else None}
                     for e in db.scalars(select(Evidence).where(Evidence.crawl_job_id == j.id).order_by(Evidence.id))]
    return d


class CrawlStart(BaseModel):
    brand_ids: list[int] | None = None
    chat: bool = True


@router.post("/crawls/start", status_code=202, dependencies=[Depends(deny_in_public)])
async def start_crawl(body: CrawlStart) -> dict:
    if any(not t.done() for t in _running.values()):
        raise HTTPException(409, "a crawl batch is already running")
    if not body.brand_ids or len(set(body.brand_ids)) > MAX_BATCH_SIZE:
        raise HTTPException(400, f"give 1-{MAX_BATCH_SIZE} brand ids; use scripts.run_research_batch for batches")
    try:
        batch, job_ids = create_jobs(body.brand_ids)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    if not job_ids:
        raise HTTPException(400, "no matching active brands")

    async def runner():
        try:
            await run_jobs(job_ids, chat=body.chat)
        except Exception:
            log.exception("batch %s failed", batch)
    _running[batch] = asyncio.create_task(runner())
    return {"batch_id": batch, "job_ids": job_ids, "status": "started"}


@router.get("/crawls", dependencies=[Depends(deny_in_public)])
def list_crawls(limit: int = 100, db: Session = Depends(get_db)) -> list[dict]:
    jobs = db.scalars(select(CrawlJob).order_by(CrawlJob.id.desc()).limit(min(limit, 500))).all()
    brands = {b.id: b for b in db.scalars(select(Brand))}
    return [job_dict(db, j, brand=brands.get(j.brand_id)) for j in jobs]


@router.get("/crawls/{crawl_id}", dependencies=[Depends(deny_in_public)])
def get_crawl(crawl_id: int, db: Session = Depends(get_db)) -> dict:
    j = db.get(CrawlJob, crawl_id)
    if j is None:
        raise HTTPException(404, "crawl not found")
    return crawl_detail(db, j)


# ------------------------------------------------------------------ dashboard
@router.get("/dashboard/stats")
def stats(request: Request, db: Session = Depends(get_db)) -> dict:
    """Aggregates. Score averages use the percentage of assessable points (points earned / assessable points x 100)
    and include only completed and partial brands with an assessable score; blocked and failed brands are excluded.
    Stored scores are not changed. This is a measure of observed reachability, not of customer-service quality."""
    brands = [b for b in researched_brands(db) if b.active]
    latest = {b.id: latest_job(db, b.id, finished_only=True) for b in brands}
    jobs = [j for j in latest.values() if j]
    scores = {j.id: _score(db, j) for j in jobs}
    included: list[float] = []
    by_ind: dict[str, list[tuple[float, bool]]] = {}
    excluded = {"blocked": 0, "failed": 0, "no_assessable_score": 0}
    for b in brands:
        j = latest[b.id]
        s = scores.get(j.id) if j else None
        if b.research_status in pub.EXCLUDED_FROM_AVERAGES:
            excluded[b.research_status] += 1
            continue
        if not pub.in_average(b.research_status, s):
            excluded["no_assessable_score"] += 1
            continue
        pct = s["pct_of_assessable"]
        included.append(pct)
        by_ind.setdefault(b.industry_group or b.industry or "Unknown", []).append((pct, bool(s["provisional"])))
    limit_types = {j.id: pub.access_limit_types(j.limitations) for j in jobs}
    total_credits = db.scalar(select(func.coalesce(func.sum(CrawlJob.credits_used), 0)))
    out = {
        "total_brands": len(brands),
        "crawled_brands": len(jobs),
        "successful_brands": sum(1 for j in jobs if j.status in ("completed", "partial") and j.pages_crawled > 0),
        "failed_brands": sum(1 for j in jobs if j.status == "failed" or j.pages_crawled == 0),
        "brands_with_visible_phone": sum(1 for j in jobs if j.phone_visible
                                         and j.phone_classification in SUPPORT_CLASSES),
        "brands_with_general_phone": sum(1 for j in jobs if j.phone_classification == GENERAL),
        "brands_with_department_phone_only": sum(1 for j in jobs if j.phone_classification == DEPARTMENT),
        "brands_with_ai_assistant": sum(1 for j in jobs if j.ai_assistant_status == "observed_in_chat"),
        "brands_with_captcha": sum(1 for t in limit_types.values() if "captcha" in t),
        "brands_with_robots_limit": sum(1 for t in limit_types.values() if "robots" in t),
        "brands_with_sign_in_limit": sum(1 for t in limit_types.values() if "sign_in" in t),
        # Unique brands with at least one CAPTCHA, robots.txt or sign-in limitation (each brand counted once).
        "brands_with_access_limit": sum(1 for t in limit_types.values() if t),
        "brands_with_live_chat": sum(1 for j in jobs if j.chat_detected),
        "brands_with_verified_human_option": sum(1 for j in jobs if j.human_option_verified),
        "brands_with_stated_human_option": sum(1 for j in jobs if j.human_option_detected
                                               and not j.human_option_verified),
        "average_score_pct": round(sum(included) / len(included), 1) if included else None,
        "average_basis": {"metric": "percent of assessable points", "brands_included": len(included),
                          "provisional_included": sum(1 for v in by_ind.values() for _, p in v if p),
                          "excluded": excluded},
        "provisional_scores": sum(1 for s in scores.values() if s and s["provisional"]),
        "industry_scores": [{"industry": k, "average_score_pct": round(sum(p for p, _ in v) / len(v), 1),
                             "brands": len(v), "provisional": sum(1 for _, pr in v if pr)}
                            for k, v in sorted(by_ind.items())],
        "pages_collected": sum(j.pages_crawled for j in jobs),
    }
    if is_public(request):
        return pub.pick(out, pub.PUBLIC_STATS_FIELDS)
    out["credits_used_all_time"] = int(total_credits or 0)
    out["crawl_running"] = (any(not t.done() for t in _running.values())
                            or bool(db.scalar(select(func.count()).select_from(CrawlJob).where(
                                CrawlJob.status.in_(["queued", "running"]),
                                CrawlJob.created_at > func.now() - text("interval '2 hours'")))))
    return out
