"""Seed brands and run a crawl batch from the command line.

  python -m scripts.run_crawl                     # all 10 brands, with chat interaction
  python -m scripts.run_crawl --brands Target,Netflix --no-chat
"""
from __future__ import annotations

import argparse
import asyncio
import json

from sqlalchemy import select

from app.core.logging import setup_logging
from app.crawler.brands import seed_brands
from app.db.models import Brand
from app.db.session import SessionLocal, init_db
from app.pipeline import resume_batch, run_batch


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--brands", help="comma-separated brand names (default: all)")
    ap.add_argument("--no-chat", action="store_true", help="skip chat interaction (Stage C)")
    ap.add_argument("--resume", action="store_true",
                    help="finish interrupted jobs (reuse stored pages and crawl-job ids, skip completed chat attempts)")
    a = ap.parse_args()
    setup_logging()
    init_db()
    with SessionLocal() as db:
        seed_brands(db)
        ids = None
        if a.brands:
            names = [n.strip() for n in a.brands.split(",")]
            ids = [b.id for b in db.scalars(select(Brand).where(Brand.name.in_(names)))]
            missing = set(names) - {b.name for b in db.scalars(select(Brand).where(Brand.id.in_(ids)))}
            if missing:
                raise SystemExit(f"unknown brands: {missing}")
    if a.resume:
        job_ids, stats = asyncio.run(resume_batch(ids, chat=not a.no_chat))
        print(json.dumps({"resumed_job_ids": job_ids, **stats}, indent=2))
        return
    batch, stats = asyncio.run(run_batch(ids, chat=not a.no_chat))
    print(json.dumps({"batch_id": batch, **stats}, indent=2))


if __name__ == "__main__":
    main()
