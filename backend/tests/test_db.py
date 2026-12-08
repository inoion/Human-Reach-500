"""Database integration tests. Skipped if Postgres is not reachable. All writes are rolled back."""
import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import Brand, CrawledPage, CrawlJob
from app.db.session import check_db, engine, init_db

pytestmark = pytest.mark.skipif(not check_db()[0], reason="PostgreSQL not reachable")

EXPECTED = {"brands", "crawl_jobs", "crawled_pages", "support_channels",
            "chat_interactions", "evidence", "score_history"}


def test_tables_exist():
    init_db()
    assert EXPECTED <= set(inspect(engine).get_table_names())


def test_duplicate_page_in_same_crawl_rejected():
    with engine.connect() as conn:
        trans = conn.begin()
        s = Session(bind=conn, join_transaction_mode="create_savepoint")
        try:
            b = Brand(name="__test_brand__", industry="Test", website="https://t.example",
                      domain="t.example", homepage_url="https://t.example/")
            job = CrawlJob(brand=b, status="running")
            s.add_all([b, job])
            s.flush()
            s.add(CrawledPage(crawl_job_id=job.id, url="https://t.example/help",
                              normalized_url="https://t.example/help"))
            s.flush()
            s.add(CrawledPage(crawl_job_id=job.id, url="https://t.example/help#x",
                              normalized_url="https://t.example/help"))
            with pytest.raises(IntegrityError):
                s.flush()
        finally:
            s.close()
            trans.rollback()
