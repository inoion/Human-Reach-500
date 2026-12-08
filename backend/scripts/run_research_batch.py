"""Phase 2 batch runner (500-brand expansion).

  python -m scripts.run_research_batch --seed                 # load/refresh the 500-brand master list (no crawling)
  python -m scripts.run_research_batch --next --dry-run       # show + validate the next 10 brands (no credits)
  python -m scripts.run_research_batch --next                 # crawl the next batch of up to 10 brands
  python -m scripts.run_research_batch --resume <batch_id>    # finish an incomplete batch (no re-crawls)
  python -m scripts.run_research_batch --auto [--max-batches N]  # batches of 10, one at a time, until a
                                                              # budget / memory / error / health stop
  python -m scripts.run_research_batch --list                 # batch history and progress
  python -m scripts.run_research_batch --report               # regenerate docs/PHASE2_PROGRESS_REPORT.md

Limits come from the existing settings (3 brands in parallel, 2 browser sessions, 10 pages, depth 2,
memory guard) and from the credit budgets (MAX_CREDITS_PER_BRAND, MAX_CREDITS_PER_BATCH,
PHASE2_CREDIT_BUDGET in .env). --next runs exactly one batch; --auto runs batches strictly one after another.
"""
from __future__ import annotations

import argparse
import asyncio
import json

from app.core.logging import setup_logging
from app.crawler.brands import seed_brands
from app.db.session import SessionLocal, init_db
from app.pipeline import resume_research_batch, run_auto, run_research_batch
from app.research import MAX_BATCH_SIZE, progress, seed_master, select_next_batch


def main() -> None:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--seed", action="store_true")
    g.add_argument("--next", action="store_true")
    g.add_argument("--resume", metavar="BATCH_ID")
    g.add_argument("--list", action="store_true")
    g.add_argument("--report", action="store_true")
    g.add_argument("--auto", action="store_true")
    ap.add_argument("--max-batches", type=int, default=None)
    ap.add_argument("--size", type=int, default=None, help=f"default RESEARCH_BATCH_SIZE (max {MAX_BATCH_SIZE})")
    ap.add_argument("--dry-run", action="store_true", help="select and validate only; no crawl, no credits")
    ap.add_argument("--no-validate", action="store_true")
    ap.add_argument("--no-chat", action="store_true")
    a = ap.parse_args()
    setup_logging()
    init_db()
    with SessionLocal() as db:
        seed_brands(db)
        seeded = seed_master(db)
    if a.seed:
        with SessionLocal() as db:
            p = progress(db)
        print(json.dumps({"seed": seeded, "master_list_brands": p["master_list_brands"],
                          "phase1_brands": p["phase1_brands"]}, indent=2))
    elif a.next and a.dry_run:
        with SessionLocal() as db:
            brands = asyncio.run(select_next_batch(db, a.size, validate=not a.no_validate))
            print(json.dumps([{"id": b.id, "rank": b.master_rank, "name": b.name, "industry_group": b.industry_group,
                               "homepage": b.homepage_url, "website_check": b.website_check} for b in brands], indent=2))
    elif a.next:
        out = asyncio.run(run_research_batch(a.size, chat=not a.no_chat, validate=not a.no_validate))
        print(json.dumps(out, indent=2, default=str))
    elif a.auto:
        print(json.dumps(asyncio.run(run_auto(a.max_batches, chat=not a.no_chat)), indent=2, default=str))
    elif a.resume:
        print(json.dumps(asyncio.run(resume_research_batch(a.resume, chat=not a.no_chat)), indent=2, default=str))
    elif a.list:
        with SessionLocal() as db:
            p = progress(db)
        print(json.dumps({k: v for k, v in p.items() if k != "industries"}, indent=2, default=str))
    elif a.report:
        from scripts.progress_report import write_report
        print(write_report())


if __name__ == "__main__":
    main()
