"""Content-quality assessment.

An HTTP 200 is not proof of a successful extraction: the body may be a bot
challenge, an empty JS shell, or an error page. `assess_html` classifies the
body so the fetcher can decide whether to escalate to a costlier tier.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

from bs4 import BeautifulSoup


class ContentQuality(str, Enum):
    OK = "ok"
    EMPTY = "empty"              # little or no body at all
    JS_REQUIRED = "js_required"  # SPA shell / "enable JavaScript" page
    BLOCKED = "blocked"          # bot challenge, CAPTCHA, access denied
    NOT_FOUND = "not_found"      # target returned 404


# Signals of bot-protection / interstitial pages. Matched case-insensitively
# against raw HTML (some markers live in scripts, not visible text).
_BLOCK_MARKERS = [
    r"captcha",
    r"are you a (?:robot|human)",
    r"access denied",
    r"pardon our interruption",
    r"request unsuccessful\. incapsula",
    r"_incapsula_resource",
    r"px-captcha",
    r"perimeterx",
    r"cf-chl-",
    r"checking your browser before accessing",
    r"attention required! \| cloudflare",
    r"datadome",
    r"verify you are human",
    r"unusual traffic from your computer",
    r"robot check",
    r"robot or human",
    r"confirm that you(?:'|&#39;|’)?re (?:a )?human",
]
_BLOCK_RE = re.compile("|".join(_BLOCK_MARKERS), re.IGNORECASE)

_JS_MARKERS = re.compile(
    r"(please )?enable javascript|javascript is (disabled|required)|you need to enable javascript",
    re.IGNORECASE,
)
_EMPTY_ROOT_RE = re.compile(
    r"<div[^>]+id=[\"'](root|app|__next|__nuxt)[\"'][^>]*>\s*</div>", re.IGNORECASE
)

MIN_VISIBLE_TEXT = 400   # chars of visible text for a page to count as real content
EMPTY_HTML_BYTES = 200


@dataclass
class Assessment:
    quality: ContentQuality
    visible_text_chars: int
    link_count: int
    title: str | None
    reason: str

    @property
    def ok(self) -> bool:
        return self.quality is ContentQuality.OK


def visible_text(soup: BeautifulSoup) -> str:
    for tag in soup(["script", "style", "noscript", "template", "svg"]):
        tag.decompose()
    return re.sub(r"\s+", " ", soup.get_text(" ", strip=True))


def assess_html(html: str | None, status_code: int = 200) -> Assessment:
    if status_code == 404:
        return Assessment(ContentQuality.NOT_FOUND, 0, 0, None, "target returned 404")
    if not html or not html.strip():
        return Assessment(ContentQuality.EMPTY, 0, 0, None, "response body empty")

    soup = BeautifulSoup(html, "lxml")
    title = soup.title.get_text(strip=True) if soup.title else None
    links = len(soup.find_all("a", href=True))
    text = visible_text(soup)
    n = len(text)

    # Block detection. Real pages often reference "captcha" in scripts/config
    # (e.g. target.com), so where the marker appears matters:
    #   title           -> blocked
    #   visible text    -> blocked only if the page is thin
    #   raw HTML only   -> blocked only if the page is very thin
    title_hit = _BLOCK_RE.search(title or "")
    text_hit = _BLOCK_RE.search(text)
    raw_hit = _BLOCK_RE.search(html)
    reason = None
    if title_hit:
        reason = f"bot-protection marker in title: {title_hit.group(0)!r}"
    elif text_hit and (links < 15 or n < 1000):
        reason = f"bot-protection marker in visible text: {text_hit.group(0)!r}"
    elif raw_hit and links < 10 and n < 600:
        reason = f"bot-protection marker in markup of near-empty page: {raw_hit.group(0)!r}"
    if reason:
        return Assessment(ContentQuality.BLOCKED, n, links, title, reason)

    if len(html.strip()) < EMPTY_HTML_BYTES:
        return Assessment(ContentQuality.EMPTY, n, links, title, "response body tiny")

    if n < MIN_VISIBLE_TEXT:
        if _JS_MARKERS.search(html) or _EMPTY_ROOT_RE.search(html) or links < 5:
            return Assessment(ContentQuality.JS_REQUIRED, n, links, title,
                              "thin content; page appears to need JavaScript rendering")
        return Assessment(ContentQuality.EMPTY, n, links, title, "too little visible text")

    return Assessment(ContentQuality.OK, n, links, title, "content looks valid")
