"""Database schema.

Design notes
- A crawl_job is one scan of one brand. All findings hang off a crawl_job, so
  history is preserved and scans can be compared over time.
- Unknown values are NULL, never guessed. Booleans that may be unknown are
  nullable (NULL = not verified).
- Uniqueness constraints prevent duplicate records within a crawl.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, utcnow

JSONType = JSON().with_variant(JSONB(), "postgresql")


class Brand(TimestampMixin, Base):
    __tablename__ = "brands"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    industry: Mapped[str | None] = mapped_column(String(100))
    website: Mapped[str] = mapped_column(String(500), nullable=False)
    domain: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    homepage_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Phase 2 master-list metadata (NULL for brands added outside the master list).
    brand_key: Mapped[str | None] = mapped_column(String(120), unique=True)   # stable unique identifier
    industry_group: Mapped[str | None] = mapped_column(String(100))          # one of 16 master-list groups
    master_rank: Mapped[int | None] = mapped_column(Integer)                 # batch order (1..500)
    phase: Mapped[int | None] = mapped_column(Integer)                       # 1 = initial study, 2 = expansion
    # pending|in_progress|interrupted|completed|partial|blocked|failed (derived from the latest job)
    research_status: Mapped[str | None] = mapped_column(String(30))
    crawl_status: Mapped[str | None] = mapped_column(String(30))             # latest crawl_jobs.status
    website_check: Mapped[str | None] = mapped_column(String(300))           # "ok: ..." | "invalid: ..."

    crawl_jobs: Mapped[list[CrawlJob]] = relationship(back_populates="brand", cascade="all, delete-orphan")


class CrawlJob(TimestampMixin, Base):
    __tablename__ = "crawl_jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    brand_id: Mapped[int] = mapped_column(ForeignKey("brands.id", ondelete="CASCADE"), index=True)
    # Groups jobs started together by one "run crawl" action.
    batch_id: Mapped[str | None] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(30), default="queued", nullable=False)  # queued|running|completed|partial|failed
    page_crawl_status: Mapped[str | None] = mapped_column(String(30))
    interaction_status: Mapped[str | None] = mapped_column(String(30))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pages_crawled: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    credits_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failure_reason: Mapped[str | None] = mapped_column(Text)
    request_log: Mapped[list | None] = mapped_column(JSONType)  # redacted per-request log
    # credits by request type (robots / page / chat ...), budget and stop notes; written incrementally
    credit_breakdown: Mapped[dict | None] = mapped_column(JSONType)

    # Extracted summary fields (NULL = unknown / not verified)
    phone_number: Mapped[str | None] = mapped_column(String(50))
    phone_visible: Mapped[bool | None] = mapped_column(Boolean)
    phone_clicks: Mapped[int | None] = mapped_column(Integer)
    chat_detected: Mapped[bool | None] = mapped_column(Boolean)
    chat_provider: Mapped[str | None] = mapped_column(String(100))
    human_option_detected: Mapped[bool | None] = mapped_column(Boolean)
    human_option_text: Mapped[str | None] = mapped_column(Text)
    human_option_clicks: Mapped[int | None] = mapped_column(Integer)
    ai_disclosure_detected: Mapped[bool | None] = mapped_column(Boolean)
    ai_disclosure_text: Mapped[str | None] = mapped_column(Text)
    phone_source_url: Mapped[str | None] = mapped_column(String(2000))
    # chat_widget = observed in an opened widget (verified); page_text = stated on a page only
    human_option_source: Mapped[str | None] = mapped_column(String(30))
    human_option_verified: Mapped[bool | None] = mapped_column(Boolean)
    chat_clicks: Mapped[int | None] = mapped_column(Integer)
    support_page_urls: Mapped[list | None] = mapped_column(JSONType)
    contact_page_urls: Mapped[list | None] = mapped_column(JSONType)
    robots_note: Mapped[str | None] = mapped_column(Text)
    requests_ok: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    requests_failed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    playwright_requests: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    playwright_credits_estimated: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # Research-review fields (score v2). NULL = not reviewed / not verified.
    # general_support | department_support | sales | legal_corporate | not_verified
    phone_classification: Mapped[str | None] = mapped_column(String(30))
    phone_department: Mapped[str | None] = mapped_column(String(200))
    # observed_in_chat | mentioned_on_page | not_observed | not_verified
    ai_assistant_status: Mapped[str | None] = mapped_column(String(30))
    ai_assistant_name: Mapped[str | None] = mapped_column(String(100))
    # verified_in_chat | stated_on_page | not_found_in_inspected | not_verified
    human_option_status: Mapped[str | None] = mapped_column(String(30))
    limitations: Mapped[list | None] = mapped_column(JSONType)   # [{type: captcha|robots|sign_in, detail}]
    review_notes: Mapped[list | None] = mapped_column(JSONType)

    brand: Mapped[Brand] = relationship(back_populates="crawl_jobs")
    pages: Mapped[list[CrawledPage]] = relationship(back_populates="crawl_job", cascade="all, delete-orphan")
    channels: Mapped[list[SupportChannel]] = relationship(back_populates="crawl_job", cascade="all, delete-orphan")
    chat_interactions: Mapped[list[ChatInteraction]] = relationship(back_populates="crawl_job", cascade="all, delete-orphan")
    evidence: Mapped[list[Evidence]] = relationship(back_populates="crawl_job", cascade="all, delete-orphan")
    scores: Mapped[list[ScoreHistory]] = relationship(back_populates="crawl_job", cascade="all, delete-orphan")


class ResearchBatch(TimestampMixin, Base):
    """One batch of up to 10 brands (Phase 2). Jobs link to it through crawl_jobs.batch_id."""
    __tablename__ = "research_batches"

    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    batch_number: Mapped[int] = mapped_column(Integer, nullable=False)   # 0 = Phase 1 initial study
    phase: Mapped[int] = mapped_column(Integer, nullable=False)
    brand_ids: Mapped[list | None] = mapped_column(JSONType)
    status: Mapped[str] = mapped_column(String(30), default="running", nullable=False)  # running|finished|stopped
    stop_reason: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    run_stats: Mapped[dict | None] = mapped_column(JSONType)


class CrawledPage(TimestampMixin, Base):
    __tablename__ = "crawled_pages"
    __table_args__ = (UniqueConstraint("crawl_job_id", "normalized_url", name="uq_page_per_crawl"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    crawl_job_id: Mapped[int] = mapped_column(ForeignKey("crawl_jobs.id", ondelete="CASCADE"), index=True)
    url: Mapped[str] = mapped_column(String(2000), nullable=False)
    normalized_url: Mapped[str] = mapped_column(String(2000), nullable=False)
    page_type: Mapped[str | None] = mapped_column(String(30))      # homepage|support|contact|help|other
    discovered_via: Mapped[str | None] = mapped_column(String(30))  # homepage|link|fallback_path
    depth: Mapped[int | None] = mapped_column(Integer)  # clicks from homepage; NULL = not reached by clicking
    parent_url: Mapped[str | None] = mapped_column(String(2000))
    link_text: Mapped[str | None] = mapped_column(String(500))
    http_status: Mapped[int | None] = mapped_column(Integer)
    content_quality: Mapped[str | None] = mapped_column(String(30))
    fetch_tier: Mapped[str | None] = mapped_column(String(30))
    title: Mapped[str | None] = mapped_column(String(500))
    text_excerpt: Mapped[str | None] = mapped_column(Text)
    html_path: Mapped[str | None] = mapped_column(String(1000))
    credits_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    crawl_job: Mapped[CrawlJob] = relationship(back_populates="pages")


class SupportChannel(TimestampMixin, Base):
    __tablename__ = "support_channels"
    __table_args__ = (UniqueConstraint("crawl_job_id", "channel_type", "value", name="uq_channel_per_crawl"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    crawl_job_id: Mapped[int] = mapped_column(ForeignKey("crawl_jobs.id", ondelete="CASCADE"), index=True)
    channel_type: Mapped[str] = mapped_column(String(30), nullable=False)  # phone|chat|email|form|social|other
    value: Mapped[str] = mapped_column(String(1000), nullable=False)
    label: Mapped[str | None] = mapped_column(String(500))
    source_url: Mapped[str | None] = mapped_column(String(2000))
    clicks_from_homepage: Mapped[int | None] = mapped_column(Integer)
    confidence: Mapped[float | None] = mapped_column(Float)

    crawl_job: Mapped[CrawlJob] = relationship(back_populates="channels")


class ChatInteraction(TimestampMixin, Base):
    __tablename__ = "chat_interactions"

    id: Mapped[int] = mapped_column(primary_key=True)
    crawl_job_id: Mapped[int] = mapped_column(ForeignKey("crawl_jobs.id", ondelete="CASCADE"), index=True)
    page_url: Mapped[str] = mapped_column(String(2000), nullable=False)
    provider: Mapped[str | None] = mapped_column(String(100))
    detection_method: Mapped[str | None] = mapped_column(String(100))  # script|iframe|selector|text
    launcher_selector: Mapped[str | None] = mapped_column(String(1000))
    method: Mapped[str | None] = mapped_column(String(30))   # js_scenario|playwright|static
    status: Mapped[str] = mapped_column(String(30), nullable=False)  # detected|opened|failed|blocked|auth_required|not_attempted
    steps: Mapped[list | None] = mapped_column(JSONType)     # ordered interaction steps
    visible_options: Mapped[list | None] = mapped_column(JSONType)
    human_option_text: Mapped[str | None] = mapped_column(Text)
    clicks_to_human: Mapped[int | None] = mapped_column(Integer)
    ai_disclosure_text: Mapped[str | None] = mapped_column(Text)
    screenshot_path: Mapped[str | None] = mapped_column(String(1000))
    screenshots: Mapped[list | None] = mapped_column(JSONType)
    page_depth: Mapped[int | None] = mapped_column(Integer)
    widget_clicks: Mapped[int | None] = mapped_column(Integer)
    credits_used: Mapped[int | None] = mapped_column(Integer)
    failure_reason: Mapped[str | None] = mapped_column(Text)
    # Set by research review when a record is not a chat attempt (e.g. a site-search panel).
    excluded_reason: Mapped[str | None] = mapped_column(Text)

    crawl_job: Mapped[CrawlJob] = relationship(back_populates="chat_interactions")


class Evidence(TimestampMixin, Base):
    __tablename__ = "evidence"
    __table_args__ = (UniqueConstraint("crawl_job_id", "finding", "source_url", "snippet_hash",
                                       name="uq_evidence_per_crawl"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    crawl_job_id: Mapped[int] = mapped_column(ForeignKey("crawl_jobs.id", ondelete="CASCADE"), index=True)
    finding: Mapped[str] = mapped_column(String(50), nullable=False)  # phone|chat_widget|human_option|ai_disclosure|support_page
    evidence_type: Mapped[str] = mapped_column(String(30), nullable=False)  # text_snippet|screenshot|html|selector
    source_url: Mapped[str] = mapped_column(String(2000), nullable=False)
    snippet: Mapped[str | None] = mapped_column(Text)
    snippet_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    file_path: Mapped[str | None] = mapped_column(String(1000))
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    crawl_job: Mapped[CrawlJob] = relationship(back_populates="evidence")


class ScoreHistory(TimestampMixin, Base):
    __tablename__ = "score_history"
    __table_args__ = (UniqueConstraint("crawl_job_id", "scoring_version", name="uq_score_per_crawl_version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    crawl_job_id: Mapped[int] = mapped_column(ForeignKey("crawl_jobs.id", ondelete="CASCADE"), index=True)
    brand_id: Mapped[int] = mapped_column(ForeignKey("brands.id", ondelete="CASCADE"), index=True)
    scoring_version: Mapped[str] = mapped_column(String(20), nullable=False)
    total_score: Mapped[float | None] = mapped_column(Float)
    provisional: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    breakdown: Mapped[dict | None] = mapped_column(JSONType)
    missing_evidence: Mapped[list | None] = mapped_column(JSONType)

    crawl_job: Mapped[CrawlJob] = relationship(back_populates="scores")
