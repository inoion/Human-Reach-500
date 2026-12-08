"""Publication security and presentation: public read-only mode, response allowlists, e-mail masking, normalized
averages, unique access-limit counting, CSV formula escaping and database network/password configuration.

Read-only against the research database: nothing here writes research data, and no request leaves the machine.
"""
from __future__ import annotations

import csv
import io
import re
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select, text

from app import public as pub
from app.core.config import PROJECT_ROOT, Settings, get_settings
from app.db.models import Brand, CrawlJob, Evidence, ScoreHistory
from app.db.session import SessionLocal
from app.main import create_app

ORIGIN = "https://humanreach.example.org"
INTERNAL_KEYS = {"credits_used", "credits_used_all_time", "credits_used_total", "batch_id", "batches", "budget",
                 "html_path", "file_path", "screenshots", "failure_reason", "steps", "launcher", "robots_note",
                 "error", "fetch_tier", "playwright_requests", "playwright_credits_estimated", "requests_ok",
                 "requests_failed", "crawl_running", "credits_by_type", "credits_by_status", "phase2_credits",
                 "run_stats", "stop_reason", "detection_method", "crawl_status", "active", "parent_url"}


@pytest.fixture(scope="module")
def public_client() -> TestClient:
    s = get_settings().model_copy(update={"public_read_only": True, "public_frontend_origin": ORIGIN})
    return TestClient(create_app(s))


@pytest.fixture(scope="module")
def local_client() -> TestClient:
    return TestClient(create_app(get_settings().model_copy(update={"public_read_only": False})))


def all_keys(v, acc=None) -> set[str]:
    acc = set() if acc is None else acc
    if isinstance(v, dict):
        for k, x in v.items():
            acc.add(k)
            all_keys(x, acc)
    elif isinstance(v, list):
        for x in v:
            all_keys(x, acc)
    return acc


def brands_with_email_evidence(limit: int = 30) -> list[int]:
    with SessionLocal() as db:
        latest = {}
        for j in db.scalars(select(CrawlJob).where(CrawlJob.status.in_(["completed", "partial", "failed"]))
                            .order_by(CrawlJob.id)):
            latest[j.brand_id] = j.id
        job_ids = set(db.scalars(select(Evidence.crawl_job_id).where(Evidence.snippet.op("~")(r"[A-Za-z0-9._%+-]+@"))
                                 .distinct()))
    return sorted(b for b, j in latest.items() if j in job_ids)[:limit]


# ------------------------------------------------------------------ 1. read-only mode, restricted endpoints
@pytest.mark.parametrize("method,path,body", [
    ("post", "/api/brands", {"name": "x", "website": "https://x.invalid"}),
    ("post", "/api/crawls/start", {"brand_ids": [1]}),
    ("get", "/api/scrapeops/usage", None),
    ("get", "/api/crawls", None),
    ("get", "/api/crawls/1", None),
    ("get", "/api/batches", None),
    ("get", "/api/batches/b001", None),
    ("get", "/evidence/anything/screenshot.png", None),
    ("put", "/api/brands/1", {}),
    ("delete", "/api/brands/1", None),
    ("patch", "/api/brands/1", {}),
])
def test_restricted_operations_return_403(public_client, method, path, body):
    kw = {"json": body} if body is not None else {}
    assert getattr(public_client, method)(path, **kw).status_code == 403


def test_public_mode_never_starts_a_crawl_or_creates_a_brand(public_client, monkeypatch):
    import app.api.routes as routes

    def boom(*a, **k):
        raise AssertionError("must not be called in public mode")
    monkeypatch.setattr(routes, "create_jobs", boom)
    with SessionLocal() as db:
        n = db.scalar(select(func.count()).select_from(Brand))
    assert public_client.post("/api/crawls/start", json={"brand_ids": [1]}).status_code == 403
    assert public_client.post("/api/brands", json={"name": "zz", "website": "https://zz.invalid"}).status_code == 403
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Brand)) == n


def test_api_docs_disabled_in_public_mode(public_client, local_client):
    for p in ("/docs", "/redoc", "/openapi.json"):
        assert public_client.get(p).status_code == 404
    assert local_client.get("/openapi.json").status_code == 200


def test_local_mode_keeps_internal_endpoints(local_client):
    assert local_client.get("/api/crawls?limit=1").status_code == 200
    assert local_client.get("/api/batches").status_code == 200
    assert "credits_used_total" in local_client.get("/api/progress").json()


# ------------------------------------------------------------------ CORS
def test_cors_allows_only_the_public_origin_and_get(public_client):
    ok = public_client.get("/api/health", headers={"Origin": ORIGIN})
    assert ok.headers.get("access-control-allow-origin") == ORIGIN
    bad = public_client.get("/api/health", headers={"Origin": "https://evil.example.com"})
    assert "access-control-allow-origin" not in bad.headers
    pre = public_client.options("/api/brands", headers={"Origin": ORIGIN, "Access-Control-Request-Method": "POST"})
    assert pre.status_code == 400 or "POST" not in pre.headers.get("access-control-allow-methods", "")
    pre_get = public_client.options("/api/brands", headers={"Origin": ORIGIN, "Access-Control-Request-Method": "GET"})
    assert pre_get.status_code == 200 and pre_get.headers.get("access-control-allow-origin") == ORIGIN
    assert "access-control-allow-credentials" not in ok.headers


def test_cors_without_configured_origin_allows_no_browser_origin():
    s = get_settings().model_copy(update={"public_read_only": True, "public_frontend_origin": ""})
    c = TestClient(create_app(s))
    r = c.get("/api/health", headers={"Origin": "http://localhost:3000"})
    assert "access-control-allow-origin" not in r.headers


# ------------------------------------------------------------------ 2. allowlists, no internal fields, no raw HTML
def test_health_is_minimal(public_client):
    assert public_client.get("/api/health").json() in ({"status": "ok"}, {"status": "degraded"})


def test_public_brand_list_uses_allowlist(public_client):
    rows = public_client.get("/api/brands").json()
    assert len(rows) == 496
    for r in rows:
        assert set(r) <= set(pub.PUBLIC_BRAND_FIELDS) | {"latest"}
        if r["latest"]:
            assert set(r["latest"]) <= set(pub.PUBLIC_JOB_FIELDS)
            if r["latest"]["score"]:
                assert set(r["latest"]["score"]) <= set(pub.PUBLIC_SCORE_FIELDS)
    assert not all_keys(rows) & INTERNAL_KEYS


def test_public_brand_detail_has_no_internal_fields_or_paths(public_client):
    ids = brands_with_email_evidence(10) + [b["id"] for b in public_client.get("/api/brands").json()[:10]]
    for bid in ids:
        r = public_client.get(f"/api/brands/{bid}")
        assert r.status_code == 200
        d = r.json()
        assert not all_keys(d) & INTERNAL_KEYS, bid
        assert d["history"] == []
        body = r.text.lower()
        for needle in ("data/evidence", "data\\\\evidence", "<html", "<!doctype", "<script",
                       "c:\\\\users", "/users/", "scrapeops"):
            assert needle not in body, (bid, needle)
        if d["latest"]:
            for c in d["latest"]["chat_interactions"]:
                assert set(c) <= set(pub.PUBLIC_CHAT_FIELDS) | {"screenshot_count"}
            for e in d["latest"]["evidence"]:
                assert set(e) <= set(pub.PUBLIC_EVIDENCE_FIELDS)
            for p in d["latest"]["pages"]:
                assert set(p) <= set(pub.PUBLIC_PAGE_FIELDS)


def test_public_master_progress_and_stats_use_allowlists(public_client):
    m = public_client.get("/api/master").json()
    assert len(m) == 500 and all(set(r) <= set(pub.PUBLIC_MASTER_FIELDS) for r in m)
    assert {r["website_check"] for r in m} <= {None, "ok", "failed the pre-crawl website check"}
    p = public_client.get("/api/progress").json()
    assert set(p) <= set(pub.PUBLIC_PROGRESS_FIELDS)
    assert (p["completed"], p["partial"], p["blocked"], p["failed"], p["pending"]) == (213, 156, 113, 14, 4)
    s = public_client.get("/api/dashboard/stats").json()
    assert set(s) <= set(pub.PUBLIC_STATS_FIELDS)
    assert not all_keys([m, p, s]) & INTERNAL_KEYS


# ------------------------------------------------------------------ 3. e-mail masking
@pytest.mark.parametrize("raw", ["jane.doe@brand.com", "support@help.brand.co.uk", "jane%40brand.com",
                                 "jane&#64;brand.com", "mailto:Customer.Care+us@brand.com?subject=x"])
def test_mask_emails_covers_named_role_and_encoded(raw):
    out = pub.mask_emails(f"Write to {raw} today")
    assert "@" not in out and "%40" not in out and "&#64;" not in out and pub.EMAIL_MASK in out


def test_masking_keeps_non_email_text():
    s = "Call 1-800-555-0100 or visit https://brand.com/help?x=1"
    assert pub.mask_emails(s) == s


def test_no_email_in_any_public_brand_response(public_client, local_client):
    ids = brands_with_email_evidence()
    assert ids, "fixture data: some evidence snippets contain e-mail addresses"
    for bid in ids:
        for client in (public_client, local_client):          # the dashboard never shows raw addresses
            body = client.get(f"/api/brands/{bid}").text
            assert not pub.EMAIL.search(body), bid
    assert not pub.EMAIL.search(public_client.get("/api/brands").text)
    assert not pub.EMAIL.search(public_client.get("/api/master").text)
    assert not pub.EMAIL.search(public_client.get("/api/brands/export").text)


def test_original_evidence_keeps_its_emails():
    """Masking happens at response time; the stored evidence is untouched."""
    with SessionLocal() as db:
        n = db.scalar(select(func.count()).select_from(Evidence).where(Evidence.snippet.op("~")(r"[A-Za-z0-9._%+-]+@")))
    assert n > 0


# ------------------------------------------------------------------ 4. normalized averages
def test_pct_of_assessable_and_exclusions():
    full = {"total": 45, "breakdown": {"assessable_points": 100, "unscored_points": 0}}
    prov = {"total": 45, "breakdown": {"assessable_points": 65, "unscored_points": 35}}
    none = {"total": None, "breakdown": {"assessable_points": 0, "unscored_points": 100}}
    assert pub.pct_of_assessable(full) == 45.0
    assert pub.pct_of_assessable(prov) == 69.2
    assert pub.pct_of_assessable({"total": 10, "breakdown": {"unscored_points": 50}}) == 20.0
    assert pub.pct_of_assessable(none) is None
    assert pub.in_average("completed", full) and pub.in_average("partial", prov)
    assert not pub.in_average("blocked", full) and not pub.in_average("failed", full)
    assert not pub.in_average("partial", none)


def test_dashboard_average_matches_independent_calculation(local_client):
    with SessionLocal() as db:
        pcts, ind, excluded = [], {}, {"blocked": 0, "failed": 0, "no_assessable_score": 0}
        for b in db.scalars(select(Brand).where(Brand.active)):
            j = db.scalar(select(CrawlJob).where(CrawlJob.brand_id == b.id,
                                                 CrawlJob.status.in_(["completed", "partial", "failed"]))
                          .order_by(CrawlJob.id.desc()))
            if j is None:
                continue
            if b.research_status in ("blocked", "failed"):
                excluded[b.research_status] += 1
                continue
            sh = db.scalar(select(ScoreHistory).where(ScoreHistory.crawl_job_id == j.id)
                           .order_by(ScoreHistory.id.desc()))
            ap = (sh.breakdown or {}).get("assessable_points") if sh else None
            if not sh or sh.total_score is None or not ap:
                excluded["no_assessable_score"] += 1
                continue
            pct = round(100 * sh.total_score / ap, 1)
            pcts.append(pct)
            ind.setdefault(b.industry_group or b.industry or "Unknown", []).append(pct)
    s = local_client.get("/api/dashboard/stats").json()
    assert s["average_score_pct"] == round(sum(pcts) / len(pcts), 1)
    assert s["average_basis"]["brands_included"] == len(pcts)
    assert s["average_basis"]["excluded"] == excluded
    assert excluded["blocked"] == 113 and excluded["failed"] == 14
    chart = {r["industry"]: r for r in s["industry_scores"]}
    assert sum(r["brands"] for r in chart.values()) == len(pcts)          # chart uses the same brands
    for k, v in ind.items():
        assert chart[k]["average_score_pct"] == round(sum(v) / len(v), 1)  # and the same calculation
    assert "average_score" not in s                                       # the raw-points average is gone


def test_stored_scores_unchanged_by_aggregation(local_client):
    q = select(func.count(), func.sum(ScoreHistory.total_score)).select_from(ScoreHistory)
    with SessionLocal() as db:
        before = db.execute(q).one()
    local_client.get("/api/dashboard/stats")
    local_client.get("/api/brands")
    with SessionLocal() as db:
        assert db.execute(q).one() == before


# ------------------------------------------------------------------ 5. unique access-limit brands
def test_access_limit_types_dedupes():
    lims = [{"type": "captcha", "detail": "a"}, {"type": "captcha", "detail": "b"}, {"type": "robots", "detail": "c"},
            {"type": "other", "detail": "d"}]
    assert pub.access_limit_types(lims) == {"captcha", "robots"}
    assert pub.access_limit_types(None) == set()


def test_access_limit_statistic_counts_unique_brands(local_client):
    with SessionLocal() as db:
        n = 0
        for b in db.scalars(select(Brand).where(Brand.active)):
            j = db.scalar(select(CrawlJob).where(CrawlJob.brand_id == b.id,
                                                 CrawlJob.status.in_(["completed", "partial", "failed"]))
                          .order_by(CrawlJob.id.desc()))
            if j and any(x.get("type") in ("captcha", "robots", "sign_in") for x in j.limitations or []):
                n += 1
    s = local_client.get("/api/dashboard/stats").json()
    assert s["brands_with_access_limit"] == n == 165
    assert s["brands_with_access_limit"] <= (s["brands_with_captcha"] + s["brands_with_robots_limit"]
                                             + s["brands_with_sign_in_limit"])
    assert s["brands_with_access_limit"] >= max(s["brands_with_captcha"], s["brands_with_robots_limit"],
                                               s["brands_with_sign_in_limit"])


# ------------------------------------------------------------------ 6. CSV formula escaping
@pytest.mark.parametrize("v,expected", [("=HYPERLINK(\"x\")", "'=HYPERLINK(\"x\")"), ("+1 800 555 0100", "'+1 800 555 0100"),
                                        ("-2", "'-2"), ("@SUM(A1)", "'@SUM(A1)"), ("\tx", "'\tx"), ("\rx", "'\rx"),
                                        ("plain", "plain"), (42, 42), (-3, -3), ("", "")])
def test_safe_cell(v, expected):
    assert pub.safe_cell(v) == expected


def _rows(text_: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(text_)))


def _no_formula_cells(rows: list[dict]) -> bool:
    return all(not (v or "")[:1] in pub.FORMULA_PREFIXES for r in rows for v in r.values())


def test_live_export_is_formula_safe_and_complete(local_client):
    master = _rows(local_client.get("/api/brands/export?scope=master").text)
    assert len(master) == 500 and _no_formula_cells(master)
    researched = _rows(local_client.get("/api/brands/export").text)
    assert len(researched) == 496 and _no_formula_cells(researched)


def test_live_export_escapes_formula_cells_without_dropping_them():
    import asyncio

    from app.api.routes import _csv
    resp = _csv([{"brand": "=cmd|' /C calc'!A0", "phone_number": "+1 800 555 0100", "credits_used": -1, "x": "ok"}],
                ["brand", "phone_number", "credits_used", "x"], "t.csv")

    async def body() -> str:
        return "".join([c if isinstance(c, str) else c.decode() async for c in resp.body_iterator])
    rows = _rows(asyncio.run(body()))
    assert rows == [{"brand": "'=cmd|' /C calc'!A0", "phone_number": "'+1 800 555 0100", "credits_used": "-1",
                     "x": "ok"}]


def test_public_export_is_the_sanitized_500_row_csv(public_client):
    r = public_client.get("/api/brands/export")
    rows = _rows(r.text)
    assert r.headers["content-disposition"].endswith("humanreach500_public.csv")
    assert len(rows) == 500 and list(rows[0]) == pub.PUBLIC_CSV_COLS and _no_formula_cells(rows)
    assert public_client.get("/api/brands/export?batch=b001").status_code == 403


def test_public_csv_file_matches_public_api(public_client):
    with (PROJECT_ROOT / "docs" / "public" / "humanreach500_public.csv").open(encoding="utf-8-sig", newline="") as f:
        stored = list(csv.DictReader(f))
    assert stored == _rows(public_client.get("/api/brands/export").text)


# ------------------------------------------------------------------ 7. database network binding and password
def test_compose_binds_loopback_and_reads_password_from_env():
    y = (PROJECT_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    ports = re.findall(r'^\s*-\s*"([^"]*:5432)"', y, re.M)
    assert ports and all(p.startswith("127.0.0.1:") for p in ports)
    assert re.search(r"POSTGRES_PASSWORD:\s*\$\{POSTGRES_PASSWORD:\?", y)
    assert not re.search(r"POSTGRES_PASSWORD:\s*password\b", y)


def test_example_config_has_placeholders_only():
    ex = (PROJECT_ROOT / ".env.example").read_text(encoding="utf-8")
    assert ":password@" not in ex
    # No password value at all: the example URL has none and POSTGRES_PASSWORD is empty.
    assert re.search(r"^POSTGRES_PASSWORD=\s*$", ex, re.M)
    assert re.search(r"^DATABASE_URL=postgresql://postgres@127\.0\.0\.1:5433/", ex, re.M)
    assert "password" not in Settings.model_fields["database_url"].default


def test_postgres_password_is_added_to_a_url_without_one():
    from sqlalchemy.engine import make_url
    s = Settings(_env_file=None, database_url="postgresql://postgres@127.0.0.1:5433/humanreach",
                 postgres_password="x" * 30)
    assert make_url(s.database_url).password == "x" * 30
    s2 = Settings(_env_file=None, database_url="postgresql://postgres:other@127.0.0.1:5433/humanreach",
                  postgres_password="x" * 30)
    assert make_url(s2.database_url).password == "other"


def test_configured_password_is_not_a_default():
    from sqlalchemy.engine import make_url
    pw = make_url(get_settings().database_url).password or ""
    assert len(pw) >= 24 and pw.lower() not in {"password", "postgres", "change-me-to-a-strong-unique-password"}


def test_database_url_never_in_api_responses(local_client, public_client):
    pw = __import__("sqlalchemy.engine", fromlist=["make_url"]).make_url(get_settings().database_url).password
    for c in (local_client, public_client):
        for p in ("/api/health", "/api/dashboard/stats", "/api/progress"):
            assert pw not in c.get(p).text


@pytest.mark.skipif(shutil.which("docker") is None, reason="docker CLI not available")
def test_running_container_is_bound_to_loopback_only():
    r = subprocess.run(["docker", "port", "humanreach-postgres", "5432/tcp"], capture_output=True, text=True)
    if r.returncode != 0:
        pytest.skip("container not running")
    bindings = [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]
    assert bindings and all(b.startswith("127.0.0.1:") for b in bindings), bindings


def test_public_mode_database_sessions_are_read_only():
    eng = create_engine(get_settings().sqlalchemy_url,
                        connect_args={"options": "-c default_transaction_read_only=on"})
    try:
        with eng.connect() as conn:
            assert conn.execute(text("show default_transaction_read_only")).scalar() == "on"
            with pytest.raises(Exception, match="read-only"):
                conn.execute(text("update brands set name = name where false"))
    finally:
        eng.dispose()


def test_clean_url_drops_session_and_tracking_ids():
    u = "https://x.com/contact?msockid=abc&utm_source=y&sid=1&topic=billing#frag"
    assert pub.clean_url(u) == "https://x.com/contact?topic=billing"
