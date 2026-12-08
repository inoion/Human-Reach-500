from urllib.parse import parse_qs, urlsplit

import httpx

from app.crawler.engine import BrandCrawler
from app.db.models import Brand
from app.scraping.scrapeops_client import ScrapeOpsClient


def real_page(extra: str = "") -> str:
    body = " ".join(f"Customer support paragraph {i} with useful text." for i in range(40))
    nav = "".join(f'<a href="/c/{i}">Category {i}</a>' for i in range(12))
    return f"<html><head><title>Ex</title></head><body><p>{body}</p>{nav}{extra}</body></html>"

LINKS = {
    "https://www.ex.com/": ['<a href="/contact-us">Contact Us</a>', '<a href="/help">Help Center</a>',
                            '<a href="/deals">Deals</a>', '<a href="/account/signin">Sign in</a>'],
    "https://www.ex.com/help": ['<a href="/help/phone">Customer service phone</a>', '<a href="/help/chat">Live chat support</a>'],
    "https://www.ex.com/help/phone": ['<a href="/help/phone/deeper">Contact support deeper</a>'],
}


def site(robots_www: str, robots_help: str = "User-agent: *\nAllow: /"):
    def handler(req: httpx.Request):
        url = parse_qs(urlsplit(str(req.url)).query)["url"][0]
        if url.endswith("/robots.txt"):
            return httpx.Response(200, text=robots_www if "www." in url else robots_help)
        if url.rstrip("/") + ("/" if url.endswith(".com/") else "") in LINKS or url in LINKS:
            extra = "".join(LINKS.get(url, []))
            return httpx.Response(200, text=real_page(extra + "<p>Call customer service 1-800-555-0100</p>"))
        if "help.ex.com" in url or url.startswith("https://www.ex.com/contact-us") or "/help/" in url:
            return httpx.Response(200, text=real_page())
        return httpx.Response(404, text="nope")
    return handler


def brand():
    return Brand(id=1, name="Ex", industry="Test", website="https://www.ex.com/", domain="ex.com",
                 homepage_url="https://www.ex.com/")


async def test_crawl_depth_budget_and_exclusions(settings, no_sleep, tmp_path, monkeypatch):
    monkeypatch.setattr("app.crawler.engine.EVIDENCE_DIR", tmp_path)
    monkeypatch.setattr("app.crawler.engine.PROJECT_ROOT", tmp_path)
    settings.max_pages_per_brand = 5
    async with ScrapeOpsClient(settings, transport=httpx.MockTransport(site("User-agent: *\nDisallow: /help/chat")),
                               sleep=no_sleep) as c:
        cr = BrandCrawler(c, brand(), 1, settings)
        pages = await cr.run()
    urls = {p.url: p for p in pages}
    assert len(pages) <= 5
    assert urls["https://www.ex.com/"].depth == 0
    assert urls["https://www.ex.com/contact-us"].depth == 1
    assert all("deals" not in u and "signin" not in u for u in urls)
    assert urls["https://www.ex.com/help/chat"].skip_reason == "disallowed by robots.txt"
    assert "https://www.ex.com/help/phone/deeper" not in urls          # depth 3 never visited
    assert all(p.depth is not None and p.depth <= 2 for p in pages)


async def test_homepage_disallowed_stops_the_brand(settings, no_sleep, tmp_path, monkeypatch):
    """robots.txt disallows the homepage: the crawl stops at once (no fallback hosts, no paid requests)."""
    monkeypatch.setattr("app.crawler.engine.EVIDENCE_DIR", tmp_path)
    monkeypatch.setattr("app.crawler.engine.PROJECT_ROOT", tmp_path)
    async with ScrapeOpsClient(settings, transport=httpx.MockTransport(site("User-agent: *\nDisallow: /")),
                               sleep=no_sleep) as c:
        cr = BrandCrawler(c, brand(), 1, settings)
        pages = await cr.run()
        fetched = [l.target_url for l in c.request_log]
    assert len(pages) == 1 and pages[0].skip_reason == "disallowed by robots.txt" and pages[0].result is None
    assert cr.stop_reason and "robots.txt disallows the homepage" in cr.stop_reason
    assert fetched == ["https://www.ex.com/robots.txt"]          # nothing but the robots.txt check
