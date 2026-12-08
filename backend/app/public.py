"""Publication safety: public read-only mode, response allowlists, e-mail masking, normalized aggregates and
spreadsheet-safe CSV cells.

Everything here works on copies of API data at response time. The research database, the stored v2 scores, the
evidence rows and the files under data/evidence/ are never modified.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import HTTPException, Request

# ------------------------------------------------------------------ e-mail masking
# Matches plain, URL-encoded (%40) and HTML-entity (&#64;) addresses, personal and role-based alike.
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+(?:@|%40|&#64;)[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
EMAIL_MASK = "[email]"


def mask_emails(s: str) -> str:
    return EMAIL.sub(EMAIL_MASK, s)


def mask_deep(v: Any) -> Any:
    """Mask e-mail addresses in every string of a JSON-like structure (returns a new structure)."""
    if isinstance(v, str):
        return mask_emails(v)
    if isinstance(v, dict):
        return {k: mask_deep(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [mask_deep(x) for x in v]
    return v


# ------------------------------------------------------------------ URLs
SESSION_PARAMS = {"sid", "session", "sessionid", "session_id", "token", "access_token", "auth", "jsessionid",
                  "phpsessid",
                  # visitor/click identifiers assigned to the crawler's own visit
                  "msockid", "gclid", "fbclid", "msclkid", "mc_eid", "_hsenc", "_hsmi"}


def clean_url(u: str | None) -> str | None:
    """Drop session/token and e-mail-tracking (elq*, utm_*, mkt_tok) query parameters and the fragment."""
    if not u:
        return u
    p = urlsplit(u)
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if k.lower() not in SESSION_PARAMS
         and not k.lower().startswith(("elq", "utm_", "mkt_tok"))]
    return urlunsplit((p.scheme, p.netloc, p.path, urlencode(q), ""))


# ------------------------------------------------------------------ CSV
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(v: Any) -> Any:
    """Spreadsheet formula-injection guard: text starting with = + - @ tab or CR gets a leading apostrophe.
    Numbers are left as numbers (a negative number is data, not a formula)."""
    if isinstance(v, str) and v[:1] in FORMULA_PREFIXES:
        return "'" + v
    return v


# ------------------------------------------------------------------ public mode
def is_public(request: Request) -> bool:
    return bool(getattr(request.app.state, "public_read_only", False))


def deny_in_public(request: Request) -> None:
    """Dependency for internal-only endpoints: HTTP 403 when the API runs in public read-only mode."""
    if is_public(request):
        raise HTTPException(403, "not available in the public read-only API")


def pick(d: dict, fields: tuple[str, ...]) -> dict:
    return {f: d.get(f) for f in fields}


# Explicit public field allowlists. A field is public only if it is listed here.
PUBLIC_BRAND_FIELDS = ("id", "name", "industry", "website", "domain", "homepage_url", "brand_key",
                       "industry_group", "master_rank", "phase", "research_status")
PUBLIC_JOB_FIELDS = ("page_crawl_status", "interaction_status", "pages_crawled", "phone_number", "phone_visible",
                     "phone_clicks", "phone_source_url", "chat_detected", "chat_provider", "chat_clicks",
                     "human_option_detected", "human_option_verified", "human_option_source", "human_option_text",
                     "human_option_clicks", "ai_disclosure_detected", "ai_disclosure_text", "support_page_urls",
                     "contact_page_urls", "phone_classification", "phone_department", "ai_assistant_status",
                     "ai_assistant_name", "human_option_status", "limitations", "review_notes", "finished_at",
                     "score")
PUBLIC_SCORE_FIELDS = ("total", "provisional", "version", "breakdown", "missing_evidence", "assessable_points",
                       "pct_of_assessable")
PUBLIC_PAGE_FIELDS = ("id", "url", "page_type", "depth", "discovered_via", "http_status", "content_quality", "title",
                      "fetched_at")
PUBLIC_CHANNEL_FIELDS = ("type", "value", "label", "source_url", "clicks_from_homepage", "confidence")
PUBLIC_CHAT_FIELDS = ("id", "page_url", "method", "status", "provider", "page_depth", "widget_clicks",
                      "clicks_to_human", "visible_options", "human_option_text", "ai_disclosure_text",
                      "excluded_reason")
PUBLIC_EVIDENCE_FIELDS = ("finding", "type", "source_url", "snippet", "captured_at")
PUBLIC_SCORE_VERSION_FIELDS = ("version", "total", "provisional", "unscored_points", "phone", "human", "chat",
                               "disclosure")
PUBLIC_MASTER_FIELDS = ("id", "brand_key", "master_rank", "name", "industry_group", "industry", "website",
                        "homepage_url", "phase", "research_status", "website_check", "score", "provisional",
                        "crawled_at")
PUBLIC_PROGRESS_FIELDS = ("target_brands", "master_list_brands", "phase1_brands", "completed", "pending",
                          "in_progress", "interrupted", "partial", "blocked", "failed", "researched",
                          "completion_pct", "researched_pct", "industries")
PUBLIC_STATS_FIELDS = ("total_brands", "crawled_brands", "successful_brands", "failed_brands",
                       "brands_with_visible_phone", "brands_with_general_phone", "brands_with_department_phone_only",
                       "brands_with_ai_assistant", "brands_with_captcha", "brands_with_robots_limit",
                       "brands_with_sign_in_limit", "brands_with_access_limit", "brands_with_live_chat",
                       "brands_with_verified_human_option", "brands_with_stated_human_option",
                       "average_score_pct", "average_basis", "provisional_scores", "industry_scores",
                       "pages_collected")


def public_score(s: dict | None) -> dict | None:
    return pick(s, PUBLIC_SCORE_FIELDS) if s else None


def public_job(j: dict | None) -> dict | None:
    if j is None:
        return None
    d = pick(j, PUBLIC_JOB_FIELDS)
    d["score"] = public_score(j.get("score"))
    d["phone_source_url"] = clean_url(d["phone_source_url"])
    d["support_page_urls"] = [clean_url(u) for u in d["support_page_urls"] or []]
    d["contact_page_urls"] = [clean_url(u) for u in d["contact_page_urls"] or []]
    return d


def public_brand(b: dict) -> dict:
    d = pick(b, PUBLIC_BRAND_FIELDS)
    if "latest" in b:
        d["latest"] = public_job(b["latest"])
    return mask_deep(d)


def public_crawl_detail(c: dict | None) -> dict | None:
    if c is None:
        return None
    d = public_job(c)
    d["score_versions"] = [pick(v, PUBLIC_SCORE_VERSION_FIELDS) for v in c.get("score_versions", [])]
    d["pages"] = [{**pick(p, PUBLIC_PAGE_FIELDS), "url": clean_url(p.get("url"))} for p in c.get("pages", [])]
    d["channels"] = [{**pick(x, PUBLIC_CHANNEL_FIELDS), "source_url": clean_url(x.get("source_url"))}
                     for x in c.get("channels", [])]
    d["chat_interactions"] = [{**pick(x, PUBLIC_CHAT_FIELDS), "page_url": clean_url(x.get("page_url")),
                               "screenshot_count": len(x.get("screenshots") or [])}
                              for x in c.get("chat_interactions", [])]
    d["evidence"] = [{**pick(e, PUBLIC_EVIDENCE_FIELDS), "source_url": clean_url(e.get("source_url"))}
                     for e in c.get("evidence", [])]
    return d


def public_brand_detail(b: dict) -> dict:
    d = pick(b, PUBLIC_BRAND_FIELDS)
    d["latest"] = public_crawl_detail(b.get("latest"))
    d["history"] = []          # crawl history (credits, job ids) is internal
    return mask_deep(d)


def public_website_check(v: str | None) -> str | None:
    if not v:
        return None
    return "ok" if v.startswith("ok") else "failed the pre-crawl website check"


def public_master_row(r: dict) -> dict:
    d = pick(r, PUBLIC_MASTER_FIELDS)
    d["website_check"] = public_website_check(d["website_check"])
    return d


# ------------------------------------------------------------------ normalized aggregates
EXCLUDED_FROM_AVERAGES = ("blocked", "failed")


def assessable_points(score: dict | None) -> float | None:
    if not score:
        return None
    bd = score.get("breakdown") or {}
    if bd.get("assessable_points") is not None:
        return bd["assessable_points"]
    if bd.get("unscored_points") is not None:
        return 100 - bd["unscored_points"]
    return None


def pct_of_assessable(score: dict | None) -> float | None:
    """Points earned as a percentage of the points that could be assessed. The stored score is unchanged."""
    if not score or score.get("total") is None:
        return None
    ap = assessable_points(score)
    if not ap or ap <= 0:
        return None
    return round(100 * score["total"] / ap, 1)


def in_average(research_status: str | None, score: dict | None) -> bool:
    """Aggregates include completed and partial brands with an assessable score; blocked and failed brands and
    brands with nothing assessable are excluded."""
    return research_status not in EXCLUDED_FROM_AVERAGES and pct_of_assessable(score) is not None


def access_limit_types(limitations: list[dict] | None) -> set[str]:
    return {lim.get("type") for lim in limitations or [] if lim.get("type") in ("captcha", "robots", "sign_in")}


# ------------------------------------------------------------------ public CSV
SNAPSHOT = "2026-12-08"
PUBLIC_CSV_COLS = ["master_rank", "brand", "industry_group", "website", "study_phase", "research_status",
                   "snapshot_date", "score_v2", "assessable_points", "provisional", "score_phone_of_30",
                   "score_human_of_35", "score_chat_of_20", "score_disclosure_of_15", "phone_number",
                   "phone_classification", "phone_counts_as_support", "phone_source_url", "chat_detected",
                   "chat_provider", "chat_status", "ai_assistant", "human_option_status", "access_limitations",
                   "missing_evidence", "evidence_source_urls"]


def public_csv_rows(master: list[dict], full_export: list[dict]) -> list[dict]:
    """All master-list brands in the public CSV schema. `master` = research.master_rows(), `full_export` =
    routes.export_rows(scope="researched"). Cells are formula-escaped and e-mail-masked."""
    full = {r["brand_key"]: r for r in full_export}
    out = []
    for m in sorted(master, key=lambda r: r["master_rank"] or 0):
        r = full.get(m["brand_key"])
        status = m["research_status"]
        row: dict[str, Any] = dict.fromkeys(PUBLIC_CSV_COLS, "")
        row.update(master_rank=m["master_rank"], brand=m["name"], industry_group=m["industry_group"],
                   website=m["homepage_url"], study_phase=m["phase"], snapshot_date=SNAPSHOT,
                   research_status="skipped" if status == "pending" else status)
        if r:
            lim = [t for t, k in (("CAPTCHA", "captcha_limitation"), ("robots.txt", "robots_limitation"),
                                  ("sign-in", "sign_in_limitation")) if r[k]]
            row.update(
                score_v2=r["overall_score"], assessable_points=r["assessable_points"], provisional=r["provisional"],
                score_phone_of_30=r["score_phone"], score_human_of_35=r["score_human"],
                score_chat_of_20=r["score_chat"], score_disclosure_of_15=r["score_disclosure"],
                phone_number=r["phone_number"], phone_classification=r["phone_classification"],
                phone_counts_as_support=r["phone_counts_as_support"],
                phone_source_url=clean_url(r["phone_source_url"]) if r["phone_number"] else "",
                chat_detected=r["chat_detected"], chat_provider=r["chat_provider"], chat_status=r["chat_status"],
                ai_assistant=r["ai_assistant"], human_option_status=r["human_option_status"],
                access_limitations="; ".join(lim), missing_evidence=r["missing_evidence"],
                evidence_source_urls=" ".join(sorted({clean_url(u) for u in str(r["evidence_source_urls"]).split()})))
        out.append({k: safe_cell(mask_deep("" if v is None else str(v))) for k, v in row.items()})
    return out
