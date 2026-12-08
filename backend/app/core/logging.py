"""Logging setup with secret redaction.

Every log record passes through RedactingFilter, which masks the configured
ScrapeOps API key and any `api_key=` query value, wherever they appear.
httpx/httpcore are held at WARNING because at INFO they log full request URLs,
which would include the api_key query parameter.
"""
from __future__ import annotations

import logging
import re

_API_KEY_PARAM = re.compile(r"(api_key=)[^&\s\"']+", re.IGNORECASE)
_PROXY_AUTH = re.compile(r"(scrapeops[^:@\s]*:)[^@\s]+(@)", re.IGNORECASE)

_secrets: set[str] = set()


def register_secret(value: str | None) -> None:
    if value and len(value) >= 6:
        _secrets.add(value)


def redact(text: str) -> str:
    if not text:
        return text
    for s in _secrets:
        text = text.replace(s, "***REDACTED***")
    text = _API_KEY_PARAM.sub(r"\1***REDACTED***", text)
    text = _PROXY_AUTH.sub(r"\1***REDACTED***\2", text)
    return text


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:  # pragma: no cover - malformed record
            return True
        record.msg = redact(msg)
        record.args = None
        return True


_configured = False


def setup_logging(level: int = logging.INFO) -> None:
    global _configured
    from app.core.config import get_settings

    register_secret(get_settings().scrapeops_api_key.get_secret_value())
    if _configured:
        return
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
    handler.addFilter(RedactingFilter())
    root = logging.getLogger()
    root.setLevel(level)
    root.addHandler(handler)
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    _configured = True
