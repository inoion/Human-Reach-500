from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_never_exposes_key():
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.text
    assert "api_key" not in body.lower()
    from app.core.config import get_settings
    key = get_settings().scrapeops_api_key.get_secret_value()
    if key:
        assert key not in body


def test_brands_and_stats_and_export():
    r = client.get("/api/brands")
    assert r.status_code == 200 and len(r.json()) >= 10
    s = client.get("/api/dashboard/stats").json()
    assert s["total_brands"] >= 10 and "average_score_pct" in s
    e = client.get("/api/brands/export")
    assert e.status_code == 200 and e.text.startswith("brand,brand_key,industry_group,phase,batch_id,research_status,industry,website,crawl_job_id")


def test_evidence_path_traversal_blocked():
    assert client.get("/evidence/../../.env").status_code == 404
    assert client.get("/evidence/..%2F..%2F.env").status_code == 404


def test_unknown_brand_404():
    assert client.get("/api/brands/999999").status_code == 404
