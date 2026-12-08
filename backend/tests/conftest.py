import pytest

from app.core.config import Settings, get_settings

FAKE_KEY = "test-key-1234567890abcdef"


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        scrapeops_api_key=FAKE_KEY,
        scrapeops_max_retries=2,
        scrapeops_residential=True,
        robots_direct=False,          # tests never reach the internet; robots.txt comes from the mock
        database_url=get_settings().database_url,   # from the git-ignored .env; never hardcoded
    )


@pytest.fixture(autouse=True)
def _isolated_credit_log(tmp_path, monkeypatch):
    """Tests never append to the real data/logs/credits.jsonl."""
    monkeypatch.setattr("app.scraping.scrapeops_client.CREDIT_LOG", tmp_path / "credits.jsonl")


@pytest.fixture
def no_sleep():
    calls: list[float] = []

    async def _sleep(seconds: float) -> None:
        calls.append(seconds)

    _sleep.calls = calls  # type: ignore[attr-defined]
    return _sleep


def real_page(extra: str = "") -> str:
    body = " ".join(f"Customer support paragraph {i} with helpful text." for i in range(40))
    links = "".join(f'<a href="/help/{i}">Help {i}</a>' for i in range(20))
    return f"<html><head><title>Help Center</title></head><body><p>{body}</p>{links}{extra}</body></html>"
