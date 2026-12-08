"""Static extraction from fetched HTML.

Everything returned here carries the snippet it was derived from so it can be
stored as evidence. Nothing is inferred beyond what the page text/markup shows.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup

# --------------------------------------------------------------------------- URLs
_TRACKING_PARAMS = re.compile(r"^(utm_|ref$|ref_|refid|cid$|icid|intcmp|lnk|clkid|fbclid|gclid|mc_|_ga|sr_)", re.I)


def normalize_url(url: str) -> str:
    parts = urlsplit(url.strip())
    scheme = (parts.scheme or "https").lower()
    host = parts.netloc.lower()
    if host.endswith(":443") and scheme == "https":
        host = host[:-4]
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    if len(path) > 1 and path.endswith("/"):
        path = path[:-1]
    query = urlencode(sorted((k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                             if not _TRACKING_PARAMS.match(k)))
    return urlunsplit((scheme, host, path, query, ""))


def registrable_domain(host: str) -> str:
    parts = host.lower().split(":")[0].split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else host.lower()


def in_scope(url: str, domain: str) -> bool:
    host = urlsplit(url).netloc.lower().split(":")[0]
    return host == domain or host.endswith("." + domain)


# --------------------------------------------------------------------------- link discovery
# Anchor-text signals (spec: Contact Us, Customer Support, Help Center, Customer Service,
# Get Help, Support, Talk to Us), plus close variants.
_TEXT_SIGNALS: list[tuple[re.Pattern, int]] = [
    (re.compile(r"\bcontact\s+us\b", re.I), 12),
    (re.compile(r"\bcustomer\s+(service|support|care)\b", re.I), 12),
    (re.compile(r"\bhelp\s+(center|centre)\b", re.I), 11),
    (re.compile(r"\btalk\s+to\s+us\b", re.I), 11),
    (re.compile(r"\bget\s+help\b|\bneed\s+help\b", re.I), 10),
    (re.compile(r"\bchat\s+with\s+us\b|\blive\s+chat\b|\bchat\b", re.I), 8),
    (re.compile(r"\bcall\s+us\b|\bphone\b", re.I), 7),
    (re.compile(r"\bcontact\b", re.I), 8),
    (re.compile(r"\bsupport\b", re.I), 8),
    (re.compile(r"\bhelp\b", re.I), 6),
    (re.compile(r"\bfaqs?\b", re.I), 4),
]
_URL_SIGNALS: list[tuple[re.Pattern, int]] = [
    (re.compile(r"contact[-_]?us|/contact\b|contactus", re.I), 9),
    (re.compile(r"customer[-_]?(service|support|care)", re.I), 9),
    (re.compile(r"help[-_]?(center|centre)|need[-_]?help|/help\b|//help\.", re.I), 8),
    (re.compile(r"/support\b|//support\.", re.I), 8),
    (re.compile(r"/chat\b|live[-_]?chat", re.I), 6),
    (re.compile(r"/faq", re.I), 3),
]
# Pages we must not enter (auth, commerce, unrelated corporate sections).
_EXCLUDE = re.compile(
    r"sign[-_]?in|signin|log[-_]?in|/login|logon|/ap/|/account|myaccount|register|signup|sign[-_]?up|"
    r"/cart|checkout|/buy\b|/order|/orders|purchase|/pay\b|payment|careers|/jobs|investor|"
    r"press|newsroom|/news\b|privacy|terms|legal|cookie|sitemap|developer|affiliate|advertis|"
    r"/sell|registry|giftcard|gift-card|/deals|/shop\b|/store\b|/stores/|recall|accessibility|"
    r"\.pdf$|\.jpe?g$|\.png$|\.zip$|mailto:|tel:|javascript:",
    re.I,
)


@dataclass
class LinkCandidate:
    url: str
    text: str
    score: int


def discover_links(html: str, base_url: str, domain: str) -> list[LinkCandidate]:
    soup = BeautifulSoup(html, "lxml")
    best: dict[str, LinkCandidate] = {}
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith("#"):
            continue
        url = urljoin(base_url, href)
        if not url.startswith("http") or not in_scope(url, domain):
            continue
        norm = normalize_url(url)
        text = " ".join(filter(None, [a.get_text(" ", strip=True), a.get("aria-label"), a.get("title")]))[:200]
        path_q = urlsplit(norm).netloc + urlsplit(norm).path
        if _EXCLUDE.search(path_q) or _EXCLUDE.search(text):
            continue
        score = 0
        for rx, w in _TEXT_SIGNALS:
            if rx.search(text):
                score = max(score, w)
        url_score = 0
        for rx, w in _URL_SIGNALS:
            if rx.search("//" + path_q):
                url_score = max(url_score, w)
        score = score + url_score // 2 if score else url_score
        if score <= 0:
            continue
        prev = best.get(norm)
        if prev is None or score > prev.score:
            best[norm] = LinkCandidate(norm, re.sub(r"\s+", " ", text).strip(), score)
    return sorted(best.values(), key=lambda c: (-c.score, len(c.url)))


def classify_page(url: str, title: str | None) -> str:
    s = f"{url} {title or ''}".lower()
    if re.search(r"contact", s):
        return "contact"
    if re.search(r"customer[-_ ]?(service|care|support)|/support|support\.", s):
        return "support"
    if re.search(r"help|faq", s):
        return "help"
    return "other"


# --------------------------------------------------------------------------- text helpers
def page_text(html: str) -> str:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "template", "svg"]):
        tag.decompose()
    return re.sub(r"\s+", " ", soup.get_text(" ", strip=True))


def snippet(text: str, start: int, end: int, pad: int = 90) -> str:
    a, b = max(0, start - pad), min(len(text), end + pad)
    return ("…" if a else "") + text[a:b].strip() + ("…" if b < len(text) else "")


# --------------------------------------------------------------------------- phones
_PHONE_RE = re.compile(
    r"(?<![\w-])(?:\+?1[\s.\-]?)?(?:\((\d{3})\)\s?|(\d{3})[\s.\-])(\d{3})[\s.\-](\d{4})(?![\w-])")
_VANITY_RE = re.compile(r"(?<![\w-])(?:1[\s.\-])?(8(?:00|33|44|55|66|77|88))[\s.\-]([A-Z]{3}[\s.\-]?[A-Z]{4})\b")
_KEYPAD = {c: str(d) for d, letters in {2: "ABC", 3: "DEF", 4: "GHI", 5: "JKL", 6: "MNO", 7: "PQRS",
                                         8: "TUV", 9: "WXYZ"}.items() for c in letters}
TOLL_FREE = {"800", "833", "844", "855", "866", "877", "888"}
_SUPPORT_CTX = re.compile(r"customer|service|support|care|help|call|contact|questions|assist|agent|"
                          r"representative|speak|talk|phone|hours", re.I)
_BAD_CTX = re.compile(r"\bfax\b|media\s+(inquiries|relations)|press|investor|careers|recruit", re.I)


def _valid_nanp(area: str, exch: str) -> bool:
    return area[0] in "23456789" and exch[0] in "23456789" and area[1:] != "11" and exch[1:] != "11"


@dataclass
class PhoneHit:
    number: str          # canonical 1-XXX-XXX-XXXX
    display: str         # as written on page
    source: str          # visible_text | tel_link | jsonld
    context: str
    toll_free: bool
    support_context: bool
    excluded_context: bool


def canonical_phone(digits: str) -> str | None:
    d = re.sub(r"\D", "", digits)
    if len(d) == 11 and d.startswith("1"):
        d = d[1:]
    if len(d) != 10 or not _valid_nanp(d[:3], d[3:6]):
        return None
    return f"1-{d[:3]}-{d[3:6]}-{d[6:]}"


def extract_phones(html: str, text: str | None = None) -> list[PhoneHit]:
    text = text if text is not None else page_text(html)
    soup = BeautifulSoup(html, "lxml")
    hits: dict[tuple[str, str], PhoneHit] = {}

    def add(num: str | None, display: str, source: str, ctx: str) -> None:
        if not num:
            return
        key = (num, source)
        if key in hits:
            return
        hits[key] = PhoneHit(num, display.strip(), source, ctx, num[2:5] in TOLL_FREE,
                             bool(_SUPPORT_CTX.search(ctx)), bool(_BAD_CTX.search(ctx)))

    for m in _PHONE_RE.finditer(text):
        area = m.group(1) or m.group(2)
        add(canonical_phone(area + m.group(3) + m.group(4)), m.group(0), "visible_text",
            snippet(text, m.start(), m.end()))
    for m in _VANITY_RE.finditer(text):
        letters = re.sub(r"\W", "", m.group(2))
        add(canonical_phone(m.group(1) + "".join(_KEYPAD.get(c, c) for c in letters)),
            m.group(0), "visible_text", snippet(text, m.start(), m.end()))
    for a in soup.select('a[href^="tel:"]'):
        label = a.get_text(" ", strip=True) or a.get("aria-label") or ""
        add(canonical_phone(a["href"][4:]), a["href"][4:], "tel_link", f"link: {label}"[:200])
    for script in soup.select('script[type="application/ld+json"]'):
        for m in re.finditer(r'"telephone"\s*:\s*"([^"]+)"', script.string or ""):
            add(canonical_phone(m.group(1)), m.group(1), "jsonld", "structured data (JSON-LD telephone)")
    return list(hits.values())


# --------------------------------------------------------------------------- emails
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def extract_emails(html: str, domain: str) -> list[str]:
    soup = BeautifulSoup(html, "lxml")
    found = set()
    for a in soup.select('a[href^="mailto:"]'):
        found.add(a["href"][7:].split("?")[0].strip().lower())
    found |= {e.lower() for e in _EMAIL_RE.findall(page_text(html))}
    # Only addresses on the brand's own domain; drop image names like x@2x.png.
    return sorted(e for e in found if registrable_domain(e.split("@")[-1]) == domain
                  and not re.search(r"\.(png|jpe?g|gif|svg|webp)$", e))


# --------------------------------------------------------------------------- chat vendors
CHAT_VENDORS: dict[str, list[str]] = {
    "LivePerson": [r"lpcdn\.lpsnmedia\.net", r"liveperson\.net", r"\blptag\b", r"lpTag\."],
    "Salesforce": [r"embeddedservice", r"embedded_svc", r"salesforceliveagent", r"liveagent\.salesforce",
                   r"embeddedmessaging", r"esw\.min\.js", r"\.my\.salesforce-scrt\.com"],
    "Genesys": [r"\bgenesys\b", r"purecloud", r"mypurecloud", r"genesyscloud", r"apps\.\w+\.pure\.cloud"],
    "Nuance": [r"nuance\.com", r"\binq\.com\b", r"touchcommerce", r"nuance-chat", r"nuancechat"],
    "Zendesk": [r"zdassets\.com", r"\bzopim\b", r"zendesk\.com/embeddable", r"ze-snippet"],
    "Intercom": [r"widget\.intercom\.io", r"intercomcdn", r"intercomSettings"],
    "Ada": [r"static\.ada\.support", r"\bada\.support\b", r"adaEmbed", r"ada-embed", r"\.ada\.cx\b"],
    "Drift": [r"js\.driftt\.com", r"\bdrift\.com/", r"driftt"],
    "Sprinklr": [r"sprinklr"],
    "Amazon Connect": [r"amazon-connect", r"connect\.amazonaws"],
    "Oracle Service Cloud": [r"custhelp\.com", r"rightnowtech", r"\brightnow\b"],
    "[24]7.ai": [r"247-inc", r"\b247inc\b", r"\[24\]7", r"tfs\.247"],
    "eGain": [r"\begain\b", r"egain\.cloud"],
    "Khoros": [r"khoros", r"lithium\.com"],
    "Verint": [r"\bverint\b"],
    "Kore.ai": [r"kore\.ai", r"korebot"],
    "IBM watsonx Assistant": [r"watson-assistant", r"web-chat\.global\.assistant\.watson"],
    "Microsoft Dynamics 365": [r"omnichannelengagementhub", r"\boc-lcw\b", r"livechatwidget"],
    "Gladly": [r"gladly\.com", r"\bgladly\b"],
    "Kustomer": [r"kustomer"],
    "Freshchat": [r"freshchat", r"wchat\.freshchat"],
    "HubSpot": [r"js\.usemessages\.com"],
    "Yellow.ai": [r"yellow\.ai", r"ymchat"],
    "Google Dialogflow": [r"dialogflow", r"df-messenger"],
    "Twilio Flex": [r"flex-webchat", r"twilio-flex"],
    "Netomi": [r"netomi"],
    "Quiq": [r"goquiq", r"quiq-chat", r"quiq\.com"],
    "Glia": [r"glia\.com", r"salemove"],
    "Five9": [r"five9"],
    "NICE CXone": [r"niceincontact", r"\bcxone\b", r"brandembassy"],
    "Helpshift": [r"helpshift"],
    "Forethought": [r"forethought\.ai"],
    "ASAPP": [r"\basapp\b", r"asapp\.com", r"asappchat"],
    "Moveworks": [r"moveworks"],
}
_VENDOR_RES = {v: re.compile("|".join(p), re.I) for v, p in CHAT_VENDORS.items()}


def detect_vendors(raw: str) -> dict[str, str]:
    """vendor -> matched signature (from HTML, script URLs or network request URLs)."""
    out = {}
    for vendor, rx in _VENDOR_RES.items():
        m = rx.search(raw)
        if m:
            out[vendor] = m.group(0)
    return out


_CHAT_LAUNCHER_TEXT = re.compile(
    r"\b(chat\s+(with|now)|live\s+chat|start\s+(a\s+)?chat|chat\s+(online|support)|message\s+us|"
    r"virtual\s+assistant|ask\s+\w+\s+assistant|open\s+chat|chat)\b", re.I)


def chat_launchers(html: str) -> list[dict[str, str]]:
    """Visible elements that look like chat launchers (button/link text, aria-label, title)."""
    soup = BeautifulSoup(html, "lxml")
    out, seen = [], set()
    for el in soup.find_all(["button", "a", "div", "span"], limit=8000):
        if el.name in ("div", "span") and not (el.get("role") == "button" or el.get("aria-label")):
            continue
        label = " ".join(filter(None, [el.get_text(" ", strip=True)[:120], el.get("aria-label"), el.get("title")]))
        if not label or len(label) > 160 or not _CHAT_LAUNCHER_TEXT.search(label):
            continue
        if re.search(r"chatham|chattanooga|chatsworth|chateau", label, re.I):
            continue
        key = label.lower()
        if key in seen:
            continue
        seen.add(key)
        out.append({"tag": el.name, "label": re.sub(r"\s+", " ", label).strip(),
                    "href": el.get("href") or "", "id": el.get("id") or ""})
    return out[:20]


# --------------------------------------------------------------------------- human / AI wording
HUMAN_PATTERNS = [
    r"\b(?:talk|speak|chat|connect)\s+(?:with|to)\s+(?:a|an|one of our|our|a live|someone on our)?\s*"
    r"(?:live\s+)?(?:human|person|agent|representative|rep|specialist|associate|advisor|advisers?|expert|"
    r"team member|customer (?:service|care) (?:agent|representative|specialist)|real person)s?\b",
    r"\blive\s+(?:agent|person|representative|human)s?\b",
    r"\bhuman\s+(?:agent|support|assistance|representative)\b",
    r"\b(?:contact|reach)\s+(?:a|an|our)\s+(?:representative|agent|specialist|advisor)s?\b",
    r"\b(?:customer\s+(?:service|care|support)|care)\s+(?:representative|agent|specialist|advocate)s?\b",
    r"\bspeak\s+to\s+someone\b",
]
_HUMAN_RE = re.compile("|".join(HUMAN_PATTERNS), re.I)

AI_PATTERNS = [
    r"\b(?:virtual|digital|automated|ai|ai-powered|intelligent)\s+(?:assistant|agent|helper|chat\s?bot)\b",
    r"\bchat\s?bot\b",
    r"\bpowered\s+by\s+(?:generative\s+)?ai\b",
    r"\bgenerative\s+ai\b",
    r"\bai[- ]generated\b",
    r"\bi(?:'|’)?m\s+(?:an?\s+)?(?:virtual|automated|digital|ai)\s+(?:assistant|agent)\b",
    r"\byou(?:'re|’re|\s+are)\s+(?:chatting|talking)\s+with\s+(?:an?\s+)?(?:bot|virtual|automated|ai)\b",
    r"\b(?:i am|i'm)\s+a\s+bot\b",
]
_AI_RE = re.compile("|".join(AI_PATTERNS), re.I)


@dataclass
class TextHit:
    text: str
    snippet: str


def find_all(rx: re.Pattern, text: str, limit: int = 5) -> list[TextHit]:
    out, seen = [], set()
    for m in rx.finditer(text):
        k = m.group(0).lower()
        if k in seen:
            continue
        seen.add(k)
        out.append(TextHit(m.group(0), snippet(text, m.start(), m.end())))
        if len(out) >= limit:
            break
    return out


def find_human_options(text: str) -> list[TextHit]:
    return find_all(_HUMAN_RE, text)


def find_ai_disclosures(text: str) -> list[TextHit]:
    return find_all(_AI_RE, text)


# --------------------------------------------------------------------------- page bundle
@dataclass
class PageFindings:
    phones: list[PhoneHit] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)
    vendors: dict[str, str] = field(default_factory=dict)
    launchers: list[dict[str, str]] = field(default_factory=list)
    human: list[TextHit] = field(default_factory=list)
    ai: list[TextHit] = field(default_factory=list)


def analyze_page(html: str, domain: str) -> PageFindings:
    text = page_text(html)
    return PageFindings(
        phones=extract_phones(html, text),
        emails=extract_emails(html, domain),
        vendors=detect_vendors(html),
        launchers=chat_launchers(html),
        human=find_human_options(text),
        ai=find_ai_disclosures(text),
    )


def to_jsonable(obj) -> object:
    return json.loads(json.dumps(obj, default=lambda o: o.__dict__))
