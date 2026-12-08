"""Playwright proxy configuration for the ScrapeOps proxy-port mode.

ScrapeOps documents a proxy-port integration (host proxy.scrapeops.io:5353,
username = "scrapeops" plus dot-separated options, password = API key). It
terminates TLS itself, so the browser must ignore certificate errors. Each
browser sub-request is a separate billed ScrapeOps request, so callers should
block heavy resources (images, fonts, media).

This is NOT the Proxy API endpoint (proxy.scrapeops.io/v1/); we never treat
that HTTP endpoint as a proxy server.
"""
from __future__ import annotations

from app.core.config import Settings, get_settings
from app.core.logging import register_secret


def playwright_proxy(settings: Settings | None = None, *, residential: bool = True,
                     country: str | None = "us") -> dict[str, str] | None:
    s = settings or get_settings()
    if s.playwright_proxy.lower() != "scrapeops" or not s.scrapeops_configured:
        return None
    key = s.scrapeops_api_key.get_secret_value().strip()
    register_secret(key)
    opts = ["scrapeops"]
    if residential:
        opts.append("residential=true")
    if country:
        opts.append(f"country={country}")
    return {
        "server": f"http://{s.scrapeops_proxy_port_host}:{s.scrapeops_proxy_port}",
        "username": ".".join(opts),
        "password": key,
    }
