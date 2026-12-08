"""Write a sanitized public CSV of the final results (read-only; the database and the full export are unchanged).

  python -m scripts.public_export            -> docs/public/humanreach500_public.csv

Differences from the full export (/api/brands/export):
- all 500 master-list brands; brands never crawled are labelled "skipped" (website failed the validity check)
- internal fields removed: job/batch ids, credits, local screenshot paths, review notes, raw limitation details
- free-text fields have e-mail addresses masked; URLs have session/token and e-mail tracking (elq*, utm_*)
  query parameters removed; a phone source URL is given only when a number was saved
- cells that a spreadsheet could read as a formula (= + - @ tab CR) are prefixed with an apostrophe
- missing values stay blank (never 0); a blank score means nothing could be assessed
"""
from __future__ import annotations

import csv

from app.api.routes import export_rows, master_rows
from app.core.config import PROJECT_ROOT
from app.db.session import SessionLocal
from app.public import PUBLIC_CSV_COLS as COLS
from app.public import public_csv_rows

OUT = PROJECT_ROOT / "docs" / "public" / "humanreach500_public.csv"


def build() -> list[dict]:
    """Same rows the public read-only API serves at /api/brands/export (see app.public.public_csv_rows)."""
    with SessionLocal() as db:
        return public_csv_rows(master_rows(db), export_rows(db, "researched", None))


def write() -> str:
    rows = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        w.writerows(rows)
    return f"{OUT.name} ({len(rows)} rows)"


if __name__ == "__main__":
    print(write())
