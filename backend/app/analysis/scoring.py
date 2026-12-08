"""Roll crawl findings up into CrawlJob summary fields and a HumanReach score.

Score v2 (0-100, research metric - not a legal compliance determination). Same four components
and point values as v1; v2 applies the research review in `review.py` and two consistency rules.

  phone (30)       customer-support number, fewer clicks = more points:
                   visible at 0-1 clicks 30 | 2 clicks 24 | no known click path 18 | tel:/JSON-LD only 15
                   general customer-support line: full points; department-specific line: half
                   sales, legal/corporate or third-party numbers earn nothing
                   only a number whose purpose is not stated: unscored (not verified)
                   no customer-support number on >=2 inspected support/contact pages: 0
  human (35)       human option visible in an opened chat widget: <=3 clicks 35 | 4 clicks 30 | 5+ 25
                   only stated in page text: 20 (provisional)
                   not found on a widget's first screen: unscored (first screen is not proof of absence)
  chat (20)        widget opened without sign-in: <=2 clicks 20 | 3 clicks 16 | more 12
                   requires sign-in: 8 | none found by browser inspection: 0
                   records reviewed as not-chat (e.g. a site-search panel) are excluded
  disclosure (15)  contact/support page within 2 clicks: 5
                   >=2 support channel types (customer-support phone, chat, non-legal email): 5
                   opened widget discloses its AI or shows no undisclosed AI: 5

Any component that cannot be determined is left NULL (no points awarded or deducted),
listed in `missing_evidence`, and the score is marked provisional.
"""
from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analysis import review
from app.chat.engine import clicks_to_human
from app.db.models import Brand, ChatInteraction, CrawledPage, CrawlJob, Evidence, ScoreHistory, SupportChannel

SCORING_VERSION = "v2"  # v1 rows are kept in score_history
STATUS_RANK = ["opened", "auth_required", "launcher_not_found", "blocked", "failed", "no_chat_detected",
               "not_attempted"]


def _rank(status: str | None) -> int:
    return STATUS_RANK.index(status) if status in STATUS_RANK else len(STATUS_RANK)


def summarize(db: Session, job: CrawlJob) -> ScoreHistory:
    pages = db.scalars(select(CrawledPage).where(CrawledPage.crawl_job_id == job.id)).all()
    channels = db.scalars(select(SupportChannel).where(SupportChannel.crawl_job_id == job.id)).all()
    evidence = db.scalars(select(Evidence).where(Evidence.crawl_job_id == job.id)).all()
    all_chats = db.scalars(select(ChatInteraction).where(ChatInteraction.crawl_job_id == job.id)).all()
    brand = db.get(Brand, job.brand_id)
    bname = brand.name if brand else ""
    depth_of = {p.url: p.depth for p in pages}
    ok_support = [p for p in pages if p.content_quality == "ok" and p.page_type in ("contact", "support", "help")]

    # ---------------------------------------------------------------- review: non-chat records
    for c in all_chats:
        reason = review.CHAT_EXCLUSIONS.get((bname, c.page_url, c.method, c.status))
        if reason and c.excluded_reason != reason:
            c.excluded_reason = reason
    chats = [c for c in all_chats if not c.excluded_reason]

    # ---------------------------------------------------------------- phone
    phones = [c for c in channels if c.channel_type == "phone"]
    visible_ev = {}
    for e in evidence:
        if e.finding == "phone" and e.snippet and e.snippet.startswith("[visible_text]"):
            visible_ev.setdefault(e.source_url, []).append(e.snippet)
    phone_ev = [e for e in evidence if e.finding == "phone" and e.snippet]

    def digits(c: SupportChannel) -> str:
        return c.value.replace("-", "")[1:]

    def phone_visible(c: SupportChannel) -> bool:
        return any(any(_digits_in(s, digits(c)) for s in snips) for snips in visible_ev.values())

    def quality(c: SupportChannel) -> int:
        return phone_quality(digits(c), phone_ev, bname)

    def klass(c: SupportChannel) -> tuple[str, str | None, str]:
        ctx = [n for e in phone_ev if _digits_in(e.snippet.partition(" :: ")[0], digits(c))
               for n in [_near(e.snippet, digits(c))] if n]
        return review.classify_phone(bname, digits(c), ctx)

    phones = [c for c in phones if quality(c) != THIRD_PARTY]  # another company's number is not the brand's
    order = lambda c: (-quality(c), -(c.confidence or 0), not phone_visible(c),  # noqa: E731
                       c.value[2:5] not in {"800", "833", "844", "855", "866", "877", "888"},
                       c.clicks_from_homepage if c.clicks_from_homepage is not None else 9)
    best = None
    for wanted in ((review.GENERAL,), (review.DEPARTMENT,), None):
        pool = [c for c in phones if wanted is None or klass(c)[0] in wanted]
        if pool:
            best = sorted(pool, key=order)[0]
            break
    if best:
        cls, dept, _basis = klass(best)
        job.phone_number = best.value
        job.phone_classification, job.phone_department = cls, dept
        job.phone_visible = phone_visible(best)
        vis_depths = [depth_of.get(url) for url, snips in visible_ev.items()
                      if any(_digits_in(s, digits(best)) for s in snips)]
        vis_depths = [d for d in vis_depths if d is not None]
        job.phone_clicks = min(vis_depths) if vis_depths else best.clicks_from_homepage
        job.phone_source_url = best.source_url
    else:
        job.phone_number = job.phone_classification = job.phone_department = None
        job.phone_visible = False if len(ok_support) >= 2 else None
        job.phone_clicks = None
    other_phone_classes = sorted({klass(c)[0] for c in phones})

    # ---------------------------------------------------------------- chat
    best_chat = sorted(chats, key=lambda c: (_rank(c.status), c.method != "playwright"))[0] if chats else None
    providers = sorted({p.strip() for c in chats if c.provider for p in c.provider.split(",")} |
                       {c.value for c in channels if c.channel_type == "chat"})
    browser_checked = any(c.method == "playwright" and c.status not in ("not_attempted", "failed", "blocked")
                          for c in chats)
    if providers or any(c.status in ("opened", "auth_required") for c in chats):
        job.chat_detected = True
    elif browser_checked:
        job.chat_detected = False
    else:
        job.chat_detected = None
    job.chat_provider = ", ".join(providers) or None
    job.interaction_status = best_chat.status if best_chat else "not_attempted"
    opened = [c for c in chats if c.status == "opened"]
    chat_click_list = [(c.page_depth + c.widget_clicks) for c in opened
                       if c.page_depth is not None and c.widget_clicks is not None]
    job.chat_clicks = min(chat_click_list) if chat_click_list else None

    # ---------------------------------------------------------------- human option
    excluded_urls = {u for u, _ in review.HUMAN_EXCLUSIONS.get(bname, [])}
    verified = [c for c in opened if c.human_option_text]
    page_human = [e for e in evidence if e.finding == "human_option" and e.source_url not in excluded_urls
                  and not (e.snippet or "").startswith("[chat widget")]
    if verified:
        c = min(verified, key=lambda c: c.clicks_to_human if c.clicks_to_human is not None else 99)
        job.human_option_detected, job.human_option_verified = True, True
        job.human_option_source, job.human_option_text = "chat_widget", c.human_option_text
        job.human_option_clicks = c.clicks_to_human
        job.human_option_status = "verified_in_chat"
    elif page_human:
        e = min(page_human, key=lambda e: depth_of.get(e.source_url) if depth_of.get(e.source_url) is not None else 9)
        job.human_option_detected, job.human_option_verified = True, False
        job.human_option_source = "page_text"
        job.human_option_text = e.snippet.replace("[page text] ", "")
        job.human_option_clicks = depth_of.get(e.source_url)
        job.human_option_status = "stated_on_page"
    else:
        # Only the widget's first screen is inspected (no typing), so absence there is not proof of absence.
        job.human_option_detected = None
        job.human_option_verified = None
        job.human_option_source = job.human_option_text = job.human_option_clicks = None
        job.human_option_status = "not_found_in_inspected" if opened else "not_verified"

    # ---------------------------------------------------------------- AI assistant
    ai_rev = review.AI_REVIEW.get(bname, {})
    ai_chat = [c for c in opened if c.ai_disclosure_text]
    ai_page = [] if ai_rev.get("drop_page_ai_text") else [e for e in evidence if e.finding == "ai_disclosure"]
    if ai_chat:
        job.ai_disclosure_detected, job.ai_disclosure_text = True, ai_chat[0].ai_disclosure_text
    elif ai_page:
        job.ai_disclosure_detected, job.ai_disclosure_text = True, ai_page[0].snippet.replace("[page text] ", "")
    else:
        job.ai_disclosure_detected = False if opened else None
        job.ai_disclosure_text = None
    if ai_rev:
        job.ai_assistant_status, job.ai_assistant_name = ai_rev["status"], ai_rev.get("name")
        if ai_rev.get("discloses") and ai_rev["status"] == "observed_in_chat" and not job.ai_disclosure_text:
            job.ai_disclosure_detected, job.ai_disclosure_text = True, ai_rev["evidence"]
    else:
        job.ai_assistant_status = ("observed_in_chat" if ai_chat else "mentioned_on_page" if ai_page
                                   else "not_observed" if opened or job.chat_detected is False
                                   else "not_verified")
        job.ai_assistant_name = None

    # ---------------------------------------------------------------- limitations
    lim = []
    for c in all_chats:
        if c.status == "blocked" and not c.excluded_reason:
            lim.append({"type": "captcha", "detail": f"{c.failure_reason or 'bot verification'} ({c.page_url})"})
    for p in pages:
        if p.error and "robots" in p.error.lower():
            lim.append({"type": "robots", "detail": f"robots.txt disallows {p.url}; not fetched"})
        elif p.content_quality == "blocked":
            lim.append({"type": "captcha", "detail": f"bot-protection page at {p.url}; not bypassed"})
    budget_pages = [p for p in pages if p.error and p.error.startswith("credit budget")]
    if budget_pages:
        lim.append({"type": "credit_budget", "detail": f"credit budget (per brand or per batch) reached; {len(budget_pages)} "
                                                       "page(s) not fetched"})
    if any((c.failure_reason or "").startswith("credit budget") for c in all_chats) or \
            (job.failure_reason or "").startswith("credit budget"):
        lim.append({"type": "credit_budget", "detail": "credit budget (per brand or per batch) reached before the chat check"})
    for c in all_chats:
        if c.status == "auth_required":
            lim.append({"type": "sign_in", "detail": f"chat requires sign-in ({c.page_url})"})
    if bname in review.SIGN_IN_NOTES:
        lim.append({"type": "sign_in", "detail": review.SIGN_IN_NOTES[bname]})
    job.limitations = lim or None
    job.review_notes = review.BRAND_NOTES.get(bname) or None

    return _score(db, job, pages, channels, chats, ok_support, other_phone_classes)


_GOOD_PHONE = re.compile(r"customer (?:service|care|support)|speak (?:with|to) (?:a|an|our) (?:representative|agent|"
                         r"specialist)|contact us|call us|still have questions|support|help ?(?:line|desk)?\b", re.I)
_SALES_PHONE = re.compile(r"order now|to order|place (?:an|your) order|by phone to order|sales|switch to|"
                          r"buy now|shop now|new (?:service|customers?)|get (?:a )?deal", re.I)
_DEPT_PHONE = re.compile(r"skymiles|members?\b|pharmacy|clinic|hearing|tty|relay|international|security|"
                         r"warranty|vacations?|business|corporate|headquarters|lost|fraud", re.I)
_CONTACT_OTHER = re.compile(r"\b(?i:contact) ((?:[A-Z][\w&'.-]*\s?){1,4})")
THIRD_PARTY = -100  # phone_quality() value for a number introduced as another company's contact


def _near(snippet: str, digits10: str, before: int = 70, after: int = 25) -> str | None:
    """Text immediately around the number inside an evidence snippet ('[source] DISPLAY :: context')."""
    head, _, ctx = snippet.partition(" :: ")
    display = head.split("] ", 1)[-1].strip()
    i = ctx.find(display) if display else -1
    if i < 0:
        return ctx if _digits_in(ctx, digits10) else None
    return ctx[max(0, i - before): i + len(display) + after]


def phone_quality(digits10: str, phone_ev: list, brand_name: str) -> int:
    """Rank a phone number as the brand's main customer-support line from its stored evidence.

    Rewards support wording, structured-data listing and appearance on several pages; penalises
    sales/order lines, single-department lines and numbers introduced as another company's contact.
    """
    brand_tokens = {t.lower() for t in re.findall(r"[A-Za-z&]+", brand_name) if len(t) > 1}
    good = sales = dept = other = jsonld = False
    pages = set()
    for e in phone_ev:
        head, _, ctx = e.snippet.partition(" :: ")
        if not _digits_in(head.split("] ", 1)[-1], digits10):
            continue  # evidence row is about a different number
        pages.add(e.source_url)
        if head.startswith("[jsonld]"):
            jsonld = True
            continue
        near = _near(e.snippet, digits10) or ""
        display = head.split("] ", 1)[-1].strip()
        cut = near.find(display)
        before = near[:cut] if cut >= 0 else near
        good |= bool(_GOOD_PHONE.search(near))
        sales |= bool(_SALES_PHONE.search(before[-45:]))
        dept |= bool(_DEPT_PHONE.search(near))
        for m in _CONTACT_OTHER.finditer(before):
            words = {w.lower() for w in re.findall(r"[A-Za-z&]+", m.group(1))}
            if words and not words & ({"us", "our", "customer", "the"} | brand_tokens):
                other = True
    if other and not (good or jsonld):
        return THIRD_PARTY
    return (3 * good + 2 * jsonld + min(len(pages) - 1, 2) if pages else 0) - 4 * sales - 4 * other - 1 * dept


def _digits_in(snippet: str, digits10: str) -> bool:
    import re
    return digits10 in re.sub(r"\D", "", snippet.upper().translate(str.maketrans(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "22233344455566677778889999")))


_LEGAL_EMAIL = re.compile(r"copyright|legal|privacy|investor|abuse|press|media", re.I)
DEPARTMENT_FACTOR = 0.5  # a single-department line serves only part of the customer base


def _score(db, job, pages, channels, chats, ok_support, other_phone_classes=()) -> ScoreHistory:
    comp: dict[str, dict] = {}
    missing: list[str] = []

    # phone (30): only customer-support numbers earn points
    cls = job.phone_classification
    if job.phone_number and cls in review.SUPPORT_CLASSES:
        d = job.phone_clicks
        base = (30 if d is not None and d <= 1 else 24 if d == 2 else 18) if job.phone_visible else 15
        factor = 1 if cls == review.GENERAL else DEPARTMENT_FACTOR
        pts = round(base * factor)
        where = f"{'unknown' if d is None else d} clicks" if job.phone_visible else "tel: link / structured data only"
        kind = "general customer-support" if cls == review.GENERAL else f"department-specific ({job.phone_department})"
        comp["phone"] = {"points": pts, "max": 30, "verified": True, "classification": cls,
                         "basis": f"{kind} phone {job.phone_number}, {where}"
                                  + ("; department lines score half" if factor != 1 else "")}
    elif job.phone_number and cls == review.NOT_VERIFIED:
        comp["phone"] = {"points": None, "max": 30, "verified": False, "classification": cls,
                         "basis": f"purpose of {job.phone_number} not stated in evidence"}
        missing.append("phone: purpose of the only number found is not verified")
    elif len(ok_support) >= 2:
        found = f"; numbers found were {', '.join(other_phone_classes)}" if other_phone_classes else ""
        comp["phone"] = {"points": 0, "max": 30, "verified": True, "classification": cls,
                         "basis": f"no customer-support number on {len(ok_support)} inspected support/contact pages"
                                  + found}
    else:
        comp["phone"] = {"points": None, "max": 30, "verified": False, "classification": cls,
                         "basis": "too few support pages crawled to judge"}
        missing.append("phone: support/contact pages could not be crawled")

    # human (35)
    hs = job.human_option_status
    if hs == "verified_in_chat":
        c = job.human_option_clicks
        pts = 35 if c is not None and c <= 3 else 30 if c == 4 else 25
        comp["human"] = {"points": pts, "max": 35, "verified": True, "status": hs,
                         "basis": f"human option visible in chat widget ({'unknown' if c is None else c} clicks to select)"}
    elif hs == "stated_on_page":
        comp["human"] = {"points": 20, "max": 35, "verified": False, "status": hs,
                         "basis": "human option stated in page text; not verified inside a chat widget"}
        missing.append("human option: stated on page, not verified inside an opened chat widget")
    elif hs == "not_found_in_inspected":
        comp["human"] = {"points": None, "max": 35, "verified": False, "status": hs,
                         "basis": "not found on the chat widget's first screen or crawled pages; later chat screens"
                                  " not inspected, so availability is not verified"}
        missing.append("human option: not found within inspected content (chat first screen only)")
    else:
        comp["human"] = {"points": None, "max": 35, "verified": False, "status": hs or "not_verified",
                         "basis": "could not be determined (no widget opened, no page statement)"}
        missing.append("human option: no widget opened and no page statement found")

    # chat (20)
    status = job.interaction_status
    if any(c.status == "opened" for c in chats):
        k = job.chat_clicks
        pts = 20 if k is not None and k <= 2 else 16 if k == 3 else 12
        comp["chat"] = {"points": pts, "max": 20, "verified": True,
                        "basis": f"chat widget opened without sign-in ({'unknown' if k is None else k} clicks)"}
    elif any(c.status == "auth_required" for c in chats):
        comp["chat"] = {"points": 8, "max": 20, "verified": True, "basis": "chat requires customer sign-in"}
    elif job.chat_detected is False:
        comp["chat"] = {"points": 0, "max": 20, "verified": True,
                        "basis": "no chat widget found by browser inspection of support pages"}
    else:
        comp["chat"] = {"points": None, "max": 20, "verified": False,
                        "basis": f"chat could not be verified (interaction status: {status})"}
        missing.append(f"live chat: interaction {status}")

    # disclosure (15)
    sub, notes, unknown = 0, [], False
    reachable = [p for p in pages if p.content_quality == "ok" and p.page_type in ("contact", "support", "help")
                 and p.depth is not None and p.depth <= 2]
    if reachable:
        sub += 5; notes.append("contact/support page within 2 clicks")
    elif not ok_support:
        unknown = True
    types = {c.channel_type for c in channels if c.channel_type == "chat"
             or (c.channel_type == "email" and not _LEGAL_EMAIL.search(c.value))}
    if job.phone_classification in review.SUPPORT_CLASSES:
        types.add("phone")
    if job.chat_detected:
        types.add("chat")
    if len(types) >= 2:
        sub += 5; notes.append(f"support channels published: {', '.join(sorted(types))}")
    opened = [c for c in chats if c.status == "opened"]
    if opened:
        sub += 5
        notes.append("AI assistant discloses automation" if job.ai_assistant_status == "observed_in_chat"
                     else "no undisclosed AI observed in widget")
    else:
        unknown = True
    if unknown and sub == 0:
        sub = None
    comp["disclosure"] = {"points": sub, "max": 15, "verified": not unknown, "basis": "; ".join(notes) or "none"}
    if unknown:
        missing.append("disclosure: chat widget not inspected (AI-disclosure part unverified)")

    known = [v["points"] for v in comp.values() if v["points"] is not None]
    total = sum(known) if known else None  # nothing verifiable -> no score, not zero
    provisional = bool(missing)
    unverified_pts = sum(v["max"] for v in comp.values() if v["points"] is None)

    existing = db.scalar(select(ScoreHistory).where(ScoreHistory.crawl_job_id == job.id,
                                                    ScoreHistory.scoring_version == SCORING_VERSION))
    sh = existing or ScoreHistory(crawl_job_id=job.id, brand_id=job.brand_id, scoring_version=SCORING_VERSION)
    sh.total_score = float(total) if total is not None else None
    sh.provisional = provisional
    sh.breakdown = {**comp, "unscored_points": unverified_pts, "assessable_points": 100 - unverified_pts}
    sh.missing_evidence = missing
    if existing is None:
        db.add(sh)
    db.commit()
    return sh


def persist_chat(db: Session, job_id: int, res, page_depth: int | None, rel_fn) -> ChatInteraction:
    from app.crawler.engine import sha
    shots = [rel_fn(p) for p in res.screenshots]
    ci = ChatInteraction(
        crawl_job_id=job_id, page_url=res.page_url, provider=res.provider, detection_method=res.detection_method,
        launcher_selector=res.launcher, method=res.method, status=res.status,
        steps=res.steps, visible_options=res.visible_options or None,
        human_option_text=res.human_option_text,
        clicks_to_human=clicks_to_human(page_depth, res.widget_clicks) if res.human_option_text else None,
        ai_disclosure_text=res.ai_disclosure_text, screenshot_path=shots[-1] if shots else None,
        screenshots=shots or None, page_depth=page_depth, widget_clicks=res.widget_clicks,
        credits_used=res.credits, failure_reason=res.failure_reason,
    )
    db.add(ci)
    seen = set()

    def ev(finding, etype, snip=None, fp=None):
        h = sha((snip or fp or "") + res.method)
        if (finding, h) in seen:
            return
        seen.add((finding, h))
        exists = db.scalar(select(Evidence).where(Evidence.crawl_job_id == job_id, Evidence.finding == finding,
                                                  Evidence.source_url == res.page_url, Evidence.snippet_hash == h))
        if not exists:
            db.add(Evidence(crawl_job_id=job_id, finding=finding, evidence_type=etype, source_url=res.page_url,
                            snippet=snip, snippet_hash=h, file_path=fp))

    for s in shots:
        ev("chat_screenshot", "screenshot", f"{res.method} {res.status}", s)
    for v, sig in res.vendors.items():
        ev("chat_widget", "selector", f"[{res.method}] {v}: {sig}"[:1000])
    if res.widget_text:
        ev("chat_widget_text", "text_snippet", f"[{res.method}] {res.widget_text[:1900]}")
    if res.visible_options:
        ev("chat_options", "text_snippet", f"[{res.method}] options: " + " | ".join(res.visible_options)[:1900])
    if res.human_option_text:
        ev("human_option", "text_snippet", f"[chat widget via {res.method}] {res.human_option_text}"[:2000])
    if res.ai_disclosure_text:
        ev("ai_disclosure", "text_snippet", f"[chat widget via {res.method}] {res.ai_disclosure_text}"[:2000])
    db.commit()
    return ci
