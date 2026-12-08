from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

_settings = get_settings()
# In public read-only mode every database session is read-only at the server, so the public API cannot write
# even if a route tried to.
_connect_args = {"options": "-c default_transaction_read_only=on"} if _settings.public_read_only else {}
engine = create_engine(_settings.sqlalchemy_url, pool_pre_ping=True, future=True, connect_args=_connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_db() -> tuple[bool, str]:
    try:
        with engine.connect() as conn:
            version = conn.execute(text("select version()")).scalar_one()
        return True, version.split(",")[0]
    except Exception as exc:  # report class only; DSN may contain a password
        return False, type(exc).__name__


def init_db() -> None:
    from app.db import models  # noqa: F401  (register tables)
    from app.db.base import Base

    Base.metadata.create_all(engine)
    migrate()


# Additive, idempotent column migrations for databases created by earlier versions.
# Never drops or rewrites data.
_ADDED_COLUMNS = {
    "brands": {"brand_key": "VARCHAR(120)", "industry_group": "VARCHAR(100)", "master_rank": "INTEGER",
               "phase": "INTEGER", "research_status": "VARCHAR(30)", "crawl_status": "VARCHAR(30)",
               "website_check": "VARCHAR(300)"},
    "crawl_jobs": {"phone_classification": "VARCHAR(30)", "phone_department": "VARCHAR(200)",
                   "ai_assistant_status": "VARCHAR(30)", "ai_assistant_name": "VARCHAR(100)",
                   "human_option_status": "VARCHAR(30)", "limitations": "JSONB", "review_notes": "JSONB",
                   "credit_breakdown": "JSONB"},
    "chat_interactions": {"excluded_reason": "TEXT"},
}


def migrate() -> None:
    with engine.begin() as conn:
        for table, cols in _ADDED_COLUMNS.items():
            for col, typ in cols.items():
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col} {typ}"))
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_brands_brand_key ON brands (brand_key)"))
