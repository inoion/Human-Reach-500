"""Research-review corrections and score v2 (reads the real DB; any writes are rolled back)."""
import csv
import io

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.analysis import review
from app.analysis.scoring import summarize
from app.db.models import Brand, CrawlJob, ScoreHistory
from app.db.session import engine
from app.main import app

client = TestClient(app)


def test_reviewed_phone_classes():
    c = lambda b, n: review.classify_phone(b, n, [])[0]  # noqa: E731
    assert c("Amazon", "2062664064") == review.LEGAL
    assert c("Bank of America", "8444018500") == review.DEPARTMENT
    assert c("AT&T", "8002882020") == review.DEPARTMENT
    assert c("AT&T", "8557292527") == review.SALES
    assert c("Best Buy", "8882378289") == review.GENERAL
    assert c("Best Buy", "8002378289") == review.SALES


def test_auto_phone_classifier():
    f = lambda ctx: review.classify_phone("X", "8005550100", [ctx])[0]  # noqa: E731
    assert f("Copyright Agent Legal Department phone: 800-555-0100") == review.LEGAL
    assert f("ORDER NOW 800-555-0100") == review.SALES
    assert f("Baggage 800-555-0100") == review.DEPARTMENT
    assert f("Customer service 800-555-0100") == review.GENERAL
    assert f("800-555-0100") == review.NOT_VERIFIED
    assert review.classify_phone("X", "8005550100", [])[0] == review.NOT_VERIFIED


def _latest(db, name):
    b = db.scalar(select(Brand).where(Brand.name == name))
    return db.scalar(select(CrawlJob).where(CrawlJob.brand_id == b.id).order_by(CrawlJob.id.desc()))


@pytest.fixture()
def rollback_db():
    conn = engine.connect()
    trans = conn.begin()
    db = Session(bind=conn, join_transaction_mode="create_savepoint")
    try:
        yield db
    finally:
        db.close()
        trans.rollback()
        conn.close()


def test_v2_rules_on_real_data(rollback_db):
    db = rollback_db
    amazon = summarize(db, _latest(db, "Amazon"))
    assert amazon.breakdown["phone"]["points"] == 0           # legal number earns nothing
    assert _latest(db, "Amazon").phone_number == "1-206-266-4064"  # but is kept as evidence
    att_job = _latest(db, "AT&T")
    att = summarize(db, att_job)
    assert att_job.phone_classification == review.DEPARTMENT
    assert att.breakdown["phone"]["points"] == 12               # department line: half of 24
    for name in ("Target", "Best Buy"):                          # first chat screen is not proof of absence
        sh = summarize(db, _latest(db, name))
        assert sh.breakdown["human"]["points"] is None and sh.provisional
        assert _latest(db, name).human_option_status == "not_found_in_inspected"
    assert _latest(db, "Best Buy").ai_assistant_name == "BlueAI"
    walmart = summarize(db, _latest(db, "Walmart"))
    assert walmart.breakdown["chat"]["points"] is None           # CAPTCHA -> not verified, not zero
    assert any(l["type"] == "captcha" for l in _latest(db, "Walmart").limitations)
    assert any(l["type"] == "robots" for l in _latest(db, "Netflix").limitations)


def test_att_search_dropdown_excluded():
    with Session(engine) as db:
        rows = db.execute(text("select c.page_url, c.status, c.excluded_reason from chat_interactions c "
                               "join crawl_jobs j on j.id=c.crawl_job_id join brands b on b.id=j.brand_id "
                               "where b.name='AT&T' and c.excluded_reason is not null")).all()
    assert len(rows) == 1 and rows[0].page_url == "https://www.att.com/support"


def test_score_history_keeps_v1_and_no_duplicates():
    with Session(engine) as db:
        per_job = db.execute(text("select crawl_job_id, scoring_version, count(*) n from score_history "
                                  "group by 1, 2 having count(*) > 1")).all()
        versions = {r[0] for r in db.execute(text("select distinct scoring_version from score_history"))}
        jobs_per_brand = db.execute(text("select brand_id, count(*) from crawl_jobs group by 1 having count(*) > 1")).all()
    assert not per_job and {"v1", "v2"} <= versions and not jobs_per_brand


def test_csv_matches_db_and_api():
    r = client.get("/api/brands/export")
    rows = list(csv.DictReader(io.StringIO(r.text)))
    api = {b["name"]: b["latest"]["score"] for b in client.get("/api/brands").json() if b["latest"]}
    assert len(rows) == len(api) >= 10
    with Session(engine) as db:
        for row in rows:
            job = _latest(db, row["brand"])
            sh = db.scalar(select(ScoreHistory).where(ScoreHistory.crawl_job_id == job.id,
                                                      ScoreHistory.scoring_version == "v2"))
            if row["overall_score"] == "":   # nothing assessable (e.g. robots.txt disallows the whole site)
                assert sh.total_score is None and api[row["brand"]]["total"] is None
            else:
                assert float(row["overall_score"]) == sh.total_score == api[row["brand"]]["total"]
            assert row["provisional"] == ("Yes" if sh.provisional else "No")
            assert row["score_version"] == "v2"
            assert (row["previous_score_v1"] != "") == (row["phase"] == "1")  # v1 exists only for the initial 10
    amazon = next(r for r in rows if r["brand"] == "Amazon")
    assert amazon["phone_classification"] == "Legal or corporate contact" and amazon["phone_counts_as_support"] == "No"
