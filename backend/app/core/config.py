"""Application settings loaded from environment / the project-root .env file."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]
BACKEND_ROOT = PROJECT_ROOT / "backend"
DATA_DIR = PROJECT_ROOT / "data"
EVIDENCE_DIR = DATA_DIR / "evidence"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # SecretStr keeps the key out of repr(), str() and validation errors.
    scrapeops_api_key: SecretStr = Field(default=SecretStr(""))
    scrapeops_proxy_url: str = "https://proxy.scrapeops.io/v1/"
    scrapeops_usage_url: str = "https://backend.scrapeops.io/v1/proxy/account/usage"
    scrapeops_country: str = "us"
    # Whether the residential tier may be used as an *escalation* step.
    # It is never the first tier tried (cost control: ~10 credits vs 1).
    scrapeops_residential: bool = True
    # ScrapeOps retries upstream for up to 2 minutes; docs recommend >=120s client timeout.
    scrapeops_timeout_seconds: float = 130.0
    scrapeops_max_retries: int = 3

    # Set POSTGRES_PASSWORD (and optionally DATABASE_URL) in the project .env (git-ignored).
    # The default URL carries no password on purpose; POSTGRES_PASSWORD is added to it when it has none.
    database_url: str = "postgresql://postgres@127.0.0.1:5433/humanreach"
    postgres_password: SecretStr = Field(default=SecretStr(""))
    # Publication mode: GET-only API with public field allowlists; internal endpoints return 403.
    public_read_only: bool = False
    # Exact origin of the public dashboard (scheme://host[:port]); the only CORS origin in public mode.
    public_frontend_origin: str = ""
    max_concurrent_crawls: int = 20          # brands crawled in parallel at the start of a batch
    brand_concurrency_max: int = 30          # adaptive ceiling while memory and request health are good
    brand_concurrency_min: int = 4           # adaptive floor
    memory_reduce_mb: int = 1500             # below this much free RAM the brand concurrency is reduced
    research_batch_size: int = 25            # brands per Phase 2 batch (hard ceiling 200)
    # Expected credits of one brand, used only to decide how many brands can run at once within the batch
    # budget. Every request is still checked against the hard per-brand and per-batch limits.
    brand_credit_estimate: int = 15
    max_pages_per_brand: int = 10
    max_click_depth: int = 2

    # Request-level concurrency (ScrapeOps plan allows 200).
    scrapeops_concurrency_start: int = 200
    scrapeops_concurrency_max: int = 200
    per_domain_concurrency: int = 2

    # Playwright fallback for chat-widget interaction.
    # hybrid    = page HTML via the ScrapeOps Proxy API, rendered by local Chromium; public assets
    #             and widget scripts load directly (proxy-port mode failed to load CSS/JS, see README)
    # scrapeops = every browser request through the ScrapeOps proxy port (5353)
    # none      = Playwright disabled
    playwright_proxy: str = "hybrid"
    scrapeops_proxy_port_host: str = "proxy.scrapeops.io"
    scrapeops_proxy_port: int = 5353
    playwright_headless: bool = True
    playwright_max_sessions: int = 2          # simultaneous browser contexts
    min_free_memory_mb: int = 800             # stop gracefully below this much free RAM

    # ---- credit controls (Phase 2 cost optimization). Only this project's own logged requests count;
    # the shared ScrapeOps account total is never attributed to this project.
    max_credits_per_brand: int = 30           # hard cap per brand; further requests are refused
    max_credits_per_batch: int = 250          # a brand only starts if the batch can still afford its cap
    phase2_credit_budget: int = 6000          # all Phase 2 batches together; the auto-runner stops here
    max_consecutive_request_errors: int = 30  # repeated ScrapeOps errors stop the batch gracefully
    # robots.txt is fetched directly (free, honest user agent); ScrapeOps only if the direct fetch fails
    robots_direct: bool = True
    # Chat: Playwright first (local render of saved HTML); the ~10-credit JS Scenario only as a fallback
    # when Playwright errored on the first chat page (never after a CAPTCHA / bot check).
    chat_js_fallback: bool = True
    api_health_url: str = "http://127.0.0.1:8000/api/health"

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # The project .env takes precedence over OS-level environment variables,
        # so a machine-wide SCRAPEOPS_API_KEY cannot silently override it.
        return init_settings, dotenv_settings, env_settings, file_secret_settings

    @model_validator(mode="after")
    def _add_password_to_url(self) -> "Settings":
        """Use POSTGRES_PASSWORD when DATABASE_URL has no password, so the secret lives in one place."""
        pw = self.postgres_password.get_secret_value()
        if pw:
            from sqlalchemy.engine import make_url

            url = make_url(self.database_url)
            if not url.password:
                self.database_url = url.set(password=pw).render_as_string(hide_password=False)
        return self

    @property
    def scrapeops_configured(self) -> bool:
        return bool(self.scrapeops_api_key.get_secret_value().strip())

    @property
    def sqlalchemy_url(self) -> str:
        """Force the psycopg (v3) driver for plain postgresql:// URLs."""
        url = self.database_url
        if url.startswith("postgresql://"):
            return "postgresql+psycopg://" + url[len("postgresql://"):]
        return url


@lru_cache
def get_settings() -> Settings:
    return Settings()
