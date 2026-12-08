"""Phase 1 brand list. Homepages are the brands' official US websites."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Brand

PHASE1_BRANDS = [
    ("Walmart", "Retail", "https://www.walmart.com/"),
    ("Target", "Retail", "https://www.target.com/"),
    ("Amazon", "E-commerce", "https://www.amazon.com/"),
    ("Best Buy", "Consumer Electronics Retail", "https://www.bestbuy.com/"),
    ("Delta Air Lines", "Airline", "https://www.delta.com/"),
    ("Verizon", "Telecommunications", "https://www.verizon.com/"),
    ("AT&T", "Telecommunications", "https://www.att.com/"),
    ("Bank of America", "Banking", "https://www.bankofamerica.com/"),
    ("State Farm", "Insurance", "https://www.statefarm.com/"),
    ("Netflix", "Streaming Media", "https://www.netflix.com/"),
]


def domain_of(url: str) -> str:
    from urllib.parse import urlsplit
    host = urlsplit(url).netloc.lower().split(":")[0]
    parts = host.split(".")
    return ".".join(parts[-2:])


def seed_brands(db: Session) -> list[Brand]:
    out = []
    for name, industry, home in PHASE1_BRANDS:
        b = db.scalar(select(Brand).where(Brand.name == name))
        if b is None:
            b = Brand(name=name, industry=industry, website=home, domain=domain_of(home), homepage_url=home)
            db.add(b)
        out.append(b)
    db.commit()
    return out
