"""HumanReach 500 API."""
from __future__ import annotations

import logging

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse

from app.api.routes import router
from app.core.config import EVIDENCE_DIR, Settings, get_settings
from app.core.logging import setup_logging
from app.crawler.brands import seed_brands
from app.db.session import SessionLocal, check_db, init_db
from app.public import deny_in_public, is_public
from app.scraping.scrapeops_client import ScrapeOpsClient, ScrapeOpsError

setup_logging()
log = logging.getLogger("humanreach.api")
PUBLIC_METHODS = {"GET", "HEAD", "OPTIONS"}


def create_app(settings: Settings | None = None) -> FastAPI:
    """PUBLIC_READ_ONLY=true builds the publication API: GET only, CORS for the one configured public frontend
    origin, internal endpoints return 403, responses use field allowlists, no API docs, no evidence files and no
    database writes at startup."""
    s = settings or get_settings()
    public = s.public_read_only
    app = FastAPI(title="HumanReach 500", version="0.3.0",
                  docs_url=None if public else "/docs", redoc_url=None if public else "/redoc",
                  openapi_url=None if public else "/openapi.json")
    app.state.public_read_only = public
    if public:
        origins = [s.public_frontend_origin.rstrip("/")] if s.public_frontend_origin.strip() else []
        if not origins:
            log.warning("PUBLIC_READ_ONLY is on but PUBLIC_FRONTEND_ORIGIN is empty: no browser origin is allowed")
        app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["GET"], allow_headers=[],
                           allow_credentials=False)

        @app.middleware("http")
        async def _read_only(request: Request, call_next):
            if request.method not in PUBLIC_METHODS:
                return JSONResponse({"detail": "the public API is read-only"}, status_code=403)
            return await call_next(request)
    else:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
            allow_methods=["*"],
            allow_headers=["*"],
        )
    app.include_router(router)

    @app.on_event("startup")
    def _startup() -> None:
        if public:          # the public API never writes (no table creation, no seeding)
            return
        ok, _ = check_db()
        if ok:
            init_db()
            from app.research import seed_master
            with SessionLocal() as db:
                seed_brands(db)
                seed_master(db)

    @app.get("/api/health")
    def health(request: Request) -> dict:
        db_ok, db_info = check_db()
        if is_public(request):
            return {"status": "ok" if db_ok else "degraded"}
        st = get_settings()
        return {
            "status": "ok" if db_ok else "degraded",
            "database": {"connected": db_ok, "info": db_info},
            # Only whether a key is configured, never the key itself.
            "scrapeops": {"configured": st.scrapeops_configured, "country": st.scrapeops_country,
                          "residential_escalation_enabled": st.scrapeops_residential,
                          "playwright_mode": st.playwright_proxy},
            "limits": {"max_concurrent_crawls": st.max_concurrent_crawls,
                       "max_pages_per_brand": st.max_pages_per_brand,
                       "max_click_depth": st.max_click_depth,
                       "request_concurrency_start": st.scrapeops_concurrency_start,
                       "request_concurrency_max": st.scrapeops_concurrency_max,
                       "per_domain_concurrency": st.per_domain_concurrency},
        }

    @app.get("/api/scrapeops/usage", dependencies=[Depends(deny_in_public)])
    async def scrapeops_usage() -> dict:
        """Account credit usage (free call to the ScrapeOps backend; uses no proxy credits). Internal only."""
        if not get_settings().scrapeops_configured:
            raise HTTPException(status_code=503, detail="SCRAPEOPS_API_KEY is not configured")
        async with ScrapeOpsClient() as client:
            try:
                return await client.get_account_usage()
            except ScrapeOpsError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from None

    @app.get("/evidence/{path:path}", dependencies=[Depends(deny_in_public)])
    def evidence_file(path: str):
        """Local research environment only: screenshots as images; captured HTML as plain text (never rendered).
        The public API never serves data/evidence/."""
        root = EVIDENCE_DIR.resolve()
        target = (root / path).resolve()
        if root not in target.parents or not target.is_file():
            raise HTTPException(404, "not found")
        if target.suffix.lower() == ".png":
            return FileResponse(target, media_type="image/png")
        if target.suffix.lower() == ".html":
            return PlainTextResponse(target.read_text(encoding="utf-8", errors="ignore"))
        raise HTTPException(404, "not found")

    return app


app = create_app()
