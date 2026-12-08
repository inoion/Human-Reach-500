"""Stage B: per-brand support-page discovery and static extraction.

Flow per brand:
  1. robots.txt, fetched directly (free; ScrapeOps standard tier only if the direct fetch fails)
     -> RobotFileParser; disallowed URLs are skipped. If the homepage itself is disallowed the brand
     is stopped immediately (no fallback hosts, no chat) and recorded as blocked by robots.txt.
  2. Homepage (depth 0) via fetch_smart (cheapest tier first, escalate only on failure).
  3. Depth-1 links ranked by support relevance (anchor text + URL patterns).
  4. Depth-2 links from those pages, until MAX_PAGES_PER_BRAND URLs were attempted.
  5. If the homepage could not be fetched or yields no support links, well-known support
     paths are tried and stored with depth NULL (clicks unknown; never guessed).
Every fetched page is saved (HTML to disk, metadata + findings to PostgreSQL).

Cost / access rules: a host that answers with a CAPTCHA / bot-protection page is not requested again
(and a blocked homepage stops the brand); the per-brand credit budget stops further requests.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from sqlalchemy.orm import Session

from app.core.config import EVIDENCE_DIR, PROJECT_ROOT, Settings, get_settings
from app.db.models import Brand, CrawledPage, CrawlJob, Evidence, SupportChannel
from app.db.session import SessionLocal
from app.scraping.extract import (
    LinkCandidate, PageFindings, analyze_page, classify_page, discover_links, normalize_url, page_text,
)
from app.scraping.content import ContentQuality
from app.scraping.scrapeops_client import CreditBudgetExceeded, FetchResult, ScrapeOpsClient, ScrapeOpsError, Tier

log = logging.getLogger("humanreach.crawler")

FALLBACK_PATHS = ["/help", "/contact-us", "/customer-service", "/support", "/contactus"]
MIN_LINK_SCORE = 8
MAX_DEPTH1 = 5
ROBOTS_UA = "Mozilla/5.0 (compatible; HumanReach500-research/1.0; robots.txt check)"
ROBOTS_SKIP = "disallowed by robots.txt"
BLOCKED_HOST_SKIP = "host returned a CAPTCHA / bot-protection page; not requested again (not bypassed)"
BUDGET_SKIP = "credit budget reached; not fetched"


async def fetch_robots_direct(url: str, timeout: float = 15.0) -> tuple[int | None, str]:
    """Plain GET of a public robots.txt with an honest user agent (no proxy credits)."""
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=timeout,
                                     headers={"User-Agent": ROBOTS_UA, "Accept": "text/plain,*/*"}) as c:
            r = await c.get(url)
        return r.status_code, r.text[:500_000]
    except httpx.HTTPError:
        return None, ""


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def sha(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8", "ignore")).hexdigest()[:32]


def rel(p: Path | str) -> str:
    p = Path(p).resolve()
    try:
        return p.relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return p.as_posix()


@dataclass
class PageRecord:
    url: str
    depth: int | None
    parent: str | None
    link_text: str | None
    via: str
    result: FetchResult | None = None
    findings: PageFindings | None = None
    links: list[LinkCandidate] = field(default_factory=list)
    skip_reason: str | None = None
    html_path: str | None = None

    @property
    def ok(self) -> bool:
        return bool(self.result and self.result.ok)


class BrandCrawler:
    def __init__(self, client: ScrapeOpsClient, brand: Brand, job_id: int, settings: Settings | None = None):
        self.client = client
        self.brand = brand
        self.job_id = job_id
        self.s = settings or get_settings()
        self.domain = brand.domain
        self.max_pages = self.s.max_pages_per_brand
        self.max_depth = self.s.max_click_depth
        self.seen: set[str] = set()
        self.pages: list[PageRecord] = []
        self.robots_by_host: dict[str, RobotFileParser | None] = {}
        self.robots_notes: list[str] = []
        self._robot_locks: dict[str, asyncio.Lock] = {}
        self.out_dir = EVIDENCE_DIR / slugify(brand.name) / f"job{job_id}"
        self.blocked_hosts: set[str] = set()
        self.stop_reason: str | None = None       # set when the brand crawl is stopped early
        self.budget_hit: CreditBudgetExceeded | None = None

    # ------------------------------------------------------------------ robots (per host)
    async def _robots_for(self, host: str) -> RobotFileParser | None:
        if host in self.robots_by_host:
            return self.robots_by_host[host]
        lock = self._robot_locks.setdefault(host, asyncio.Lock())
        async with lock:
            if host in self.robots_by_host:
                return self.robots_by_host[host]
            url = f"https://{host}/robots.txt"
            rp: RobotFileParser | None = None

            def parse(status, body) -> tuple[RobotFileParser | None, str | None]:
                if status in (404, 410):
                    return None, "not found (no restrictions published)"
                if status == 200 and "user-agent" in body.lower() and "<html" not in body[:500].lower():
                    r_ = RobotFileParser()
                    r_.parse(body.splitlines())
                    return r_, "applied (user-agent *)"
                return None, None

            note = None
            if self.s.robots_direct:
                status, body = await fetch_robots_direct(url)
                rp, note = parse(status, body)
                if note:
                    note += ", fetched directly (no credits)"
            if note is None:
                try:
                    r = await self.client.fetch(url, tier=Tier.STANDARD, purpose="robots")
                    rp, note = parse(r.status_code, r.html or "")
                    note = note or f"unreadable (status {r.status_code}); only support pages crawled"
                except CreditBudgetExceeded as exc:
                    note = f"not checked: {exc}"
                except ScrapeOpsError as exc:
                    note = f"not checked: {exc}"
            self.robots_by_host[host] = rp
            self.robots_notes.append(f"{host}: {note}")
            return rp

    async def load_robots(self) -> None:
        await self._robots_for(urlsplit(self.brand.homepage_url).netloc.lower())

    @property
    def robots_note(self) -> str:
        return "robots.txt " + "; ".join(self.robots_notes) if self.robots_notes else None

    async def allowed(self, url: str) -> bool:
        rp = await self._robots_for(urlsplit(url).netloc.lower())
        return rp is None or rp.can_fetch("*", url)

    # ------------------------------------------------------------------ fetching
    async def visit(self, rec: PageRecord) -> PageRecord:
        host = urlsplit(rec.url).netloc.lower()
        if self.budget_hit is not None:
            rec.skip_reason = BUDGET_SKIP
            return rec
        if host in self.blocked_hosts:
            rec.skip_reason = BLOCKED_HOST_SKIP
            return rec
        if not await self.allowed(rec.url):
            rec.skip_reason = ROBOTS_SKIP
            return rec
        try:
            rec.result = await self.client.fetch_smart(rec.url)
        except CreditBudgetExceeded as exc:
            self.budget_hit = exc
            rec.skip_reason = f"{BUDGET_SKIP} ({exc})"
            return rec
        except ScrapeOpsError as exc:
            rec.skip_reason = f"ScrapeOps error: {exc}"
            raise
        a = rec.result.assessment
        if a is not None and a.quality is ContentQuality.BLOCKED:
            self.blocked_hosts.add(host)
        if rec.result.html and rec.result.status_code == 200:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            n = len(self.pages)
            path = self.out_dir / f"page{n:02d}_{slugify(urlsplit(rec.url).path)[:40] or 'home'}.html"
            path.write_text(rec.result.html, encoding="utf-8", errors="ignore")
            rec.html_path = rel(path)
        if rec.ok:
            rec.findings = analyze_page(rec.result.html, self.domain)
            final_url = rec.url
            rec.links = discover_links(rec.result.html, final_url, self.domain)
        return rec

    def _take(self, cands: list[LinkCandidate], limit: int, depth: int, parent: str, min_score: int) -> list[PageRecord]:
        out = []
        for c in cands:
            if len(out) >= limit:
                break
            if c.score < min_score or c.url in self.seen:
                continue
            self.seen.add(c.url)
            out.append(PageRecord(c.url, depth, parent, c.text, "link"))
        return out

    async def _visit_all(self, recs: list[PageRecord]) -> list[PageRecord]:
        done = await asyncio.gather(*(self.visit(r) for r in recs))
        self.pages.extend(done)
        return list(done)

    async def run(self) -> list[PageRecord]:
        await self.load_robots()
        home = PageRecord(normalize_url(self.brand.homepage_url), 0, None, None, "homepage")
        self.seen.add(home.url)
        await self._visit_all([home])
        # Access restrictions on the brand's own homepage stop the brand: nothing is tried elsewhere.
        if home.skip_reason == ROBOTS_SKIP:
            self.stop_reason = "robots.txt disallows the homepage; crawl stopped (not bypassed)"
            return self.pages
        if home.result and home.result.assessment and home.result.assessment.quality is ContentQuality.BLOCKED:
            self.stop_reason = "homepage returned a CAPTCHA / bot-protection page; crawl stopped (not bypassed)"
            return self.pages

        # Homepage HTML is valid but its navigation/footer is client-rendered (no support links):
        # escalate the homepage alone to a rendered fetch (one justified ~10-credit request).
        if home.ok and not any(c.score >= 6 for c in home.links):
            log.info("%s: no support links in homepage HTML; re-fetching rendered + scrolled", self.brand.name)
            resi = bool(home.result.residential)
            try:
                rendered = await self.client.fetch(
                    home.url, tier=Tier.RESIDENTIAL_RENDER if resi else Tier.RENDER, residential=resi,
                    purpose="page_render_scroll", js_scenario=[
                        {"wait": 2000}, {"scroll_y": 4000}, {"wait": 1500}, {"scroll_y": 12000},
                        {"wait": 1500}, {"scroll_y": 30000}, {"wait": 2500}])  # footer is often lazy-loaded
            except CreditBudgetExceeded as exc:
                self.budget_hit, rendered = exc, None
            if rendered is not None and rendered.ok:
                rendered.estimated_credits += home.result.estimated_credits
                if rendered.reported_credits is not None and home.result.reported_credits is not None:
                    rendered.reported_credits += home.result.reported_credits
                rendered.tiers_tried = home.result.tiers_tried + ["render+scroll"]
                home.result = rendered
                home.findings = analyze_page(rendered.html, self.domain)
                home.links = discover_links(rendered.html, home.url, self.domain)
                if home.html_path:
                    (PROJECT_ROOT / home.html_path).write_text(rendered.html, encoding="utf-8", errors="ignore")

        budget = lambda: self.max_pages - len(self.pages)
        level1: list[PageRecord] = []
        if home.ok and self.max_depth >= 1:
            take = self._take(home.links, min(MAX_DEPTH1, budget()), 1, home.url, MIN_LINK_SCORE)
            if not take:
                take = self._take(home.links, min(MAX_DEPTH1, budget()), 1, home.url, 6)
            level1 = await self._visit_all(take)

        if self.max_depth >= 2 and budget() > 0:
            merged: dict[str, tuple[LinkCandidate, str]] = {}
            for p in level1:
                for c in p.links:
                    if c.url not in merged or c.score > merged[c.url][0].score:
                        merged[c.url] = (c, p.url)
            ranked = sorted(merged.values(), key=lambda t: (-t[0].score, len(t[0].url)))
            recs = []
            for c, parent in ranked:
                if len(recs) >= budget():
                    break
                if c.score >= MIN_LINK_SCORE and c.url not in self.seen:
                    self.seen.add(c.url)
                    recs.append(PageRecord(c.url, 2, parent, c.text, "link"))
            await self._visit_all(recs)

        # Fallback: homepage unusable, or no support page reached by clicking.
        # Pages found this way have depth NULL: their click distance is unknown, never guessed.
        if budget() > 0 and self.budget_hit is None and not any(p.ok and p.depth and p.depth >= 1 for p in self.pages):
            base = f"https://{urlsplit(home.url).netloc}"
            seeds = [f"https://help.{self.domain}/"] + [base + path for path in FALLBACK_PATHS]
            recs = []
            for u in map(normalize_url, seeds):
                if u not in self.seen and len(recs) < min(3, budget()):
                    self.seen.add(u)
                    recs.append(PageRecord(u, None, None, None, "fallback_path"))
            got = await self._visit_all(recs)
            merged = sorted({c.url: c for p in got for c in p.links}.values(), key=lambda c: (-c.score, len(c.url)))
            more = []
            for c in merged:
                if len(more) >= budget():
                    break
                if c.score >= MIN_LINK_SCORE and c.url not in self.seen:
                    self.seen.add(c.url)
                    more.append(PageRecord(c.url, None, None, c.text, "fallback_link"))
            await self._visit_all(more)
        return self.pages

    # ------------------------------------------------------------------ persistence
    def persist(self, db: Session) -> None:
        job = db.get(CrawlJob, self.job_id)
        channels: set[tuple[str, str]] = set()
        evidence: set[tuple[str, str, str]] = set()

        def add_ev(finding: str, etype: str, url: str, snip: str | None, file_path: str | None = None):
            h = sha(snip or file_path or "")
            if (finding, url, h) in evidence:
                return
            evidence.add((finding, url, h))
            db.add(Evidence(crawl_job_id=job.id, finding=finding, evidence_type=etype, source_url=url,
                            snippet=snip, snippet_hash=h, file_path=file_path))

        def add_ch(ctype: str, value: str, label: str | None, url: str, depth: int | None, conf: float):
            if (ctype, value) in channels:
                return
            channels.add((ctype, value))
            db.add(SupportChannel(crawl_job_id=job.id, channel_type=ctype, value=value, label=label,
                                  source_url=url, clicks_from_homepage=depth, confidence=conf))

        # Shallowest pages first so a channel's recorded click depth is the minimum.
        ordered = sorted(self.pages, key=lambda p: (p.depth is None, p.depth or 0))
        for p in ordered:
            r = p.result
            a = r.assessment if r else None
            ptype = "homepage" if p.via == "homepage" else classify_page(p.url, a.title if a else None)
            db.add(CrawledPage(
                crawl_job_id=job.id, url=p.url, normalized_url=normalize_url(p.url), page_type=ptype,
                discovered_via=p.via, depth=p.depth, parent_url=p.parent, link_text=(p.link_text or "")[:500] or None,
                http_status=r.status_code if r else None,
                content_quality=a.quality.value if a else ("skipped" if p.skip_reason else "failed"),
                fetch_tier=r.tier.value if r and r.tier else None,
                title=(a.title or "")[:500] if a and a.title else None,
                text_excerpt=page_text(r.html)[:2000] if p.ok else None,
                html_path=p.html_path, credits_used=r.credits_used if r else 0,
                error=p.skip_reason or (r.error if r and r.error else (None if p.ok else (a.reason if a else None))),
                fetched_at=datetime.fromisoformat(r.fetched_at) if r else None,
            ))
            if not p.ok or not p.findings:
                continue
            f = p.findings
            if ptype in ("contact", "support", "help"):
                add_ev("support_page", "html", p.url, a.title if a else None, p.html_path)
            for ph in f.phones:
                if ph.excluded_context:
                    continue
                conf = 0.9 if ph.source in ("visible_text", "tel_link") and ph.support_context else 0.6
                add_ch("phone", ph.number, ph.source, p.url, p.depth, conf)
                add_ev("phone", "text_snippet", p.url, f"[{ph.source}] {ph.display} :: {ph.context}"[:2000])
            for e in f.emails:
                add_ch("email", e, None, p.url, p.depth, 0.8)
                add_ev("email", "text_snippet", p.url, e)
            for vendor, sig in f.vendors.items():
                add_ch("chat", vendor, f"static signature: {sig}", p.url, p.depth, 0.7)
                add_ev("chat_widget", "selector", p.url, f"{vendor} signature in page HTML: {sig}")
            for l in f.launchers[:5]:
                add_ev("chat_launcher", "selector", p.url, f"<{l['tag']}> {l['label']}"[:1000])
            for h in f.human:
                add_ev("human_option", "text_snippet", p.url, f"[page text] {h.snippet}"[:2000])
            for h in f.ai:
                add_ev("ai_disclosure", "text_snippet", p.url, f"[page text] {h.snippet}"[:2000])

        job.pages_crawled = sum(1 for p in self.pages if p.ok)
        job.robots_note = self.robots_note
        job.support_page_urls = [p.url for p in ordered if p.ok and p.via != "homepage"
                                 and classify_page(p.url, p.result.assessment.title) in ("support", "help")]
        job.contact_page_urls = [p.url for p in ordered if p.ok and p.via != "homepage"
                                 and classify_page(p.url, p.result.assessment.title) == "contact"]
        home = next((p for p in self.pages if p.via == "homepage"), None)
        job.page_crawl_status = ("completed" if home and home.ok and job.pages_crawled >= 3 else
                                 "partial" if job.pages_crawled > 0 else "failed")
        if self.stop_reason:
            job.failure_reason = self.stop_reason
        elif job.page_crawl_status != "completed":
            reasons = sorted({(p.skip_reason or (p.result.error if p.result and p.result.error else None)
                               or (p.result.assessment.reason if p.result and p.result.assessment else None)
                               or "unknown") for p in self.pages if not p.ok})
            job.failure_reason = "; ".join(r for r in reasons if r)[:2000] or None
        db.commit()


    def release(self) -> None:
        """Drop raw HTML and parsed link lists after persist(); the HTML is already saved on disk."""
        for p in self.pages:
            if getattr(p, "result", None) is not None:
                p.result.html = None
            p.links = []


def ok_pages_for_chat(db: Session, job_id: int, limit: int = 2) -> list[CrawledPage]:
    """Pages to try chat interaction on: chat signals first, then contact/support pages."""
    from sqlalchemy import select
    pages = db.scalars(select(CrawledPage).where(CrawledPage.crawl_job_id == job_id,
                                                 CrawledPage.content_quality == "ok")).all()
    ev = db.scalars(select(Evidence).where(Evidence.crawl_job_id == job_id,
                                           Evidence.finding.in_(["chat_widget", "chat_launcher"]))).all()
    chat_urls = {e.source_url for e in ev}
    rank = {"contact": 1, "support": 2, "help": 3, "homepage": 5, "other": 4}

    def key(p: CrawledPage):
        return (0 if p.url in chat_urls and p.page_type != "homepage" else 1,
                rank.get(p.page_type or "other", 4), p.depth if p.depth is not None else 9)
    return sorted(pages, key=key)[:limit]
