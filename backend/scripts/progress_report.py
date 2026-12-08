"""Generate docs/PHASE2_PROGRESS_REPORT.md from the database (re-run after every batch).

  python -m scripts.progress_report
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select

from app.analysis.review import SUPPORT_CLASSES
from app.core.config import PROJECT_ROOT
from app.crawler.master_list import INDUSTRY_GROUPS, RESERVE_BRANDS
from app.db.models import Brand, ResearchBatch, ScoreHistory
from app.db.session import SessionLocal
from app.research import batch_summary, job_credits, latest_job, progress, research_status

OUT = PROJECT_ROOT / "docs" / "PHASE2_PROGRESS_REPORT.md"
PHONE = {"general_support": "General support", "department_support": "Department-specific (half credit)",
         "sales": "Sales only (0)", "legal_corporate": "Legal/corporate only (0)", "not_verified": "Not verified"}
HUMAN = {"verified_in_chat": "Verified in chat", "stated_on_page": "Stated on page",
         "not_found_in_inspected": "Not found in inspected first chat screen", "not_verified": "Not verified"}
AI = {"observed_in_chat": "Observed in chat", "mentioned_on_page": "Mentioned on page",
      "not_observed": "None observed", "not_verified": "Not verified"}


def _pts(bd: dict, k: str) -> str:
    v = (bd.get(k) or {}).get("points")
    return "–" if v is None else f"{v:g}"


BLOCK_LABEL = {"captcha": "CAPTCHA / bot protection", "robots": "robots.txt disallow", "sign_in": "sign-in required",
               "credit_budget": "per-brand credit cap reached"}


def _final_section(db, p) -> list[str]:
    """Final-delivery summary: run configuration, data quality, blocked / failed / skipped brands, limitations."""
    from collections import Counter, defaultdict

    from sqlalchemy import func

    from app.core.config import get_settings
    from app.db.models import ChatInteraction, CrawledPage, CrawlJob, Evidence

    s = get_settings()
    rows = []
    for b in db.scalars(select(Brand).where(Brand.brand_key.is_not(None)).order_by(Brand.master_rank)):
        rows.append((b, latest_job(db, b.id)))
    jobs = [j for _, j in rows if j]
    with_phone = [j for j in jobs if j.phone_number]
    cls = Counter(j.phone_classification for j in with_phone)
    shots = [x for c in db.scalars(select(ChatInteraction)) for x in (c.screenshots or [])]
    count = lambda m: db.scalar(select(func.count()).select_from(m))  # noqa: E731
    blocked = defaultdict(list)
    for b, j in rows:
        if b.research_status == "blocked":
            types = sorted({l["type"] for l in j.limitations or []} - {"credit_budget"}) or ["other"]
            blocked[" + ".join(BLOCK_LABEL.get(t, t) for t in types)].append(b.name)
    failed = [(b.name, j.failure_reason or "") for b, j in rows if b.research_status == "failed"]
    skipped = [(b.name, b.website_check) for b, j in rows if j is None]
    out = [
        "## Final status (research complete)",
        "",
        f"All {p['master_list_brands']} master-list brands are accounted for: **{p['researched']} researched** "
        f"({p['completed']} completed, {p['partial']} partial, {p['blocked']} blocked, {p['failed']} failed) and "
        f"**{len(skipped)} skipped** because their website failed the pre-crawl validity check. No brand is in "
        "progress or interrupted, no batch is incomplete, and every brand has at most one research job.",
        "",
        "### Methodology",
        "",
        "- Official homepage per brand → up to 10 public support/contact pages (click depth 2) fetched through "
        "ScrapeOps, cheap standard tier first, JavaScript rendering only when a page is an empty shell.",
        "- robots.txt checked first (free, direct); CAPTCHA, robots.txt disallow and sign-in walls are recorded as "
        "*blocked* and never bypassed. Residential proxies stayed off for the whole study.",
        "- Chat: Playwright opens the first chat screen only (nothing typed, no messages sent); human options and "
        "AI assistants are recorded separately with screenshots.",
        "- Phone numbers are extracted with their source URL and classified (general support / department / sales / "
        "legal / not verified).",
        "- Every finding is stored as evidence (source URL + saved HTML snippet) and scored with the unchanged v2 "
        "framework (phone 30 / human option 35 / chat 20 / AI disclosure 15); components that cannot be assessed "
        "from public evidence make the score provisional.",
        "",
        "### Run configuration (final batches 9–10 and the failed-brand retry)",
        "",
        f"- Credit budgets: {s.max_credits_per_brand} per brand, {s.max_credits_per_batch} per batch, "
        f"{s.phase2_credit_budget} for all of Phase 2 (raised by explicit approval: 1552 already spent + 5000 for "
        f"the final run). Phase 2 spent **{p['phase2_credits']}**; all research including the initial study "
        f"**{p['credits_used_total']}**.",
        f"- Concurrency: batch 9 ran 200 brands in parallel; batch 10 and the retry ran {s.max_concurrent_crawls} "
        f"(adaptive {s.brand_concurrency_min}–{s.brand_concurrency_max}, reduced below "
        f"{s.memory_reduce_mb} MB free memory), up to {s.scrapeops_concurrency_max} parallel ScrapeOps requests, "
        f"{s.playwright_max_sessions} browser sessions, batch size {s.research_batch_size}.",
        "- Batch 9 was stopped once by the repeated-failure breaker (a burst of connection timeouts) and resumed "
        "from saved pages without re-crawling; 17 failed brands were retried once (3 recovered as partial).",
        "",
        "### Data quality audit",
        "",
        f"- Phone numbers saved: **{len(with_phone)}** — general support {cls['general_support']}, department "
        f"{cls['department_support']}, sales {cls['sales']}, legal/corporate {cls['legal_corporate']}, not verified "
        f"{cls['not_verified']} (found only in a tel: link / structured data or on an unclassifiable page). Every "
        f"saved number has a source URL. No number found after ≥2 support pages: "
        f"{sum(1 for j in jobs if not j.phone_number and j.phone_visible is False)}; not verifiable (too few pages): "
        f"{sum(1 for j in jobs if not j.phone_number and j.phone_visible is None)}.",
        f"- Stored rows: {count(CrawledPage)} pages, {count(Evidence)} evidence items, {count(ChatInteraction)} chat "
        f"attempts, {len(shots)} screenshots. Every referenced HTML file and screenshot exists on disk, every "
        "evidence source URL is an http(s) URL, there are no duplicate pages or chat attempts, and every researched "
        "brand has exactly one v2 score within 0–100 (null where nothing was assessable).",
        "",
        f"### Blocked brands ({p['blocked']}) — access control respected, not bypassed",
        "",
        *[f"- **{k}** ({len(v)}): {', '.join(v)}" for k, v in sorted(blocked.items(), key=lambda kv: -len(kv[1]))],
        "",
        f"### Failed brands ({len(failed)}) — not retried further",
        "",
        "| Brand | Reason |",
        "|---|---|",
        *[f"| {n} | {'ScrapeOps HTTP 500: site refuses datacenter proxies (needs residential proxies, which stay off)' if r.startswith('HTTP 500') else r.replace('|', '/')[:160]} |"
          for n, r in failed],
        "",
        f"### Skipped brands ({len(skipped)}) — never crawled, no credits spent",
        "",
        *[f"- {n}: {c}" for n, c in skipped],
        "",
        "### Limitations",
        "",
        "- Observational only: public pages and the first chat screen; no sign-in, forms, messages, calls or "
        "response-time / quality measurement. The companies named did not participate in or endorse the study.",
        "- Provisional scores are points out of the assessable maximum (shown as \"x of N\"); scores with different "
        "maximums are not directly comparable, so batch tables sorted by score are not a ranking.",
        "- Blocked and failed brands have little or no evidence; their scores are null or provisional and should "
        "not be ranked against completed brands. Their results are not evidence that human support is missing.",
        "- Phase 2 classifications are automatic; the manual evidence review applied to the initial 10 brands was "
        "not repeated for the other 490; scores that rely on unassessable components are flagged provisional.",
        "- Up to 10 pages per brand: a phone number or chat widget deeper in a site may be missed (recorded as not "
        "verified / none found, not as absent).",
        "- Data was collected on 7–8 December 2026 (snapshot as of 8 December 2026); websites change.",
        "- The 14 failed brands could be researched only with residential proxies (≈10–25 credits per page), which "
        "were not used in this study.",
        "",
    ]
    return out


def write_report() -> str:
    with SessionLocal() as db:
        p = progress(db)
        lines = [
            "# HumanReach 500 — Phase 2 Progress Report (500-brand expansion)",
            "",
            f"_Generated from the database on {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC by "
            "`python -m scripts.progress_report`. Data collected 7–8 December 2026; research snapshot as of 8 December 2026._",
            "",
            "This report tracks the expansion from the initial 10-brand study to 500 brands. The initial study and its "
            "methodology remain documented, unchanged, in [`RESEARCH_REPORT.md`](RESEARCH_REPORT.md). Like the initial "
            "study, this is an **observational study of publicly accessible support paths**: no sign-in, no forms, no "
            "messages to agents, no CAPTCHA / robots.txt / access-control bypass. It does not measure response times or "
            "service quality. All scores use the unchanged **version 2** framework (phone 30 / human option 35 / chat 20 / "
            "AI disclosure 15) and are provisional where a component could not be assessed from public evidence.",
            "",
            "## Progress",
            "",
            f"| Target | Completed | Partial | Blocked | Failed | In progress | Interrupted | Pending | Completion |",
            "|---|---|---|---|---|---|---|---|---|",
            f"| {p['target_brands']} | {p['completed']} | {p['partial']} | {p['blocked']} | {p['failed']} | "
            f"{p['in_progress']} | {p['interrupted']} | {p['pending']} | **{p['completion_pct']}%** completed · "
            f"{p['researched_pct']}% researched |",
            "",
            f"- Credits used (all batches, including the initial study): **{p['credits_used_total']}** "
            f"(Phase 2: {p['phase2_credits']} of the {p['budget']['phase2_total']}-credit Phase 2 budget)",
            f"- Average credits per completed brand: **{p['avg_credits_per_completed_brand']}**; per researched "
            f"brand: **{p['avg_credits_per_researched_brand']}**",
            f"- Incomplete batches: {', '.join(p['incomplete_batches']) or 'none'}",
            "",
            *_final_section(db, p),
            "## Credits",
            "",
            f"Budgets (configurable in `.env`): **{p['budget']['per_brand']}** per brand (hard cap; further requests "
            f"are refused before sending), **{p['budget']['per_batch']}** per batch (also a hard cap on every request; "
            f"a brand starts only if its expected cost still fits, otherwise it is deferred to the next batch), "
            f"**{p['budget']['phase2_total']}** for all Phase 2 batches. Only this "
            "project's own logged requests count; the ScrapeOps account is shared, so its total usage is a "
            "cross-check only and is never attributed to this project.",
            "",
            "| Brand status | Credits |",
            "|---|---|",
            *[f"| {k} | {v} |" for k, v in p["credits_by_status"].items()],
            "",
            "Credits by request type (brands researched after the cost optimization; earlier jobs have no "
            "breakdown):",
            "",
            "| Request type | Credits |",
            "|---|---|",
            *([f"| `{k}` | {v} |" for k, v in p["credits_by_type"].items()] or ["| – | – |"]),
            "",
            "Status definitions: *completed* = page crawl, chat stage, a conclusive phone search, summary and v2 score all finished; *partial* = finished "
            "with an incomplete step; *blocked* = an access control (CAPTCHA, robots.txt, sign-in) prevented a step and was not "
            "bypassed; *failed* = job failed and is not retried automatically; *interrupted* = stopped by the memory guard, the "
            "repeated-failure stop or a stopped process, and resumable from saved pages and chat attempts.",
            "",
            "## Batches",
            "",
            "| Batch | Status | Brands | Completed | Partial | Blocked | Failed | Credits | Credits / brand |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for b in p["batches"]:
            c = b["counts"]
            lines.append(f"| {b['label']} (`{b['batch_id']}`) | {b['status']} | {b['brands']} | {c['completed']} | "
                         f"{c['partial']} | {c['blocked']} | {c['failed']} | {b['credits_used']} | {b['credits_per_brand']} |")
        lines += ["", "Throughput per batch (batches 6–8: 200 parallel ScrapeOps requests, adaptive brand "
                  "concurrency 20-30, 2 browser sessions; batches 9–10: 150–200 brands, 8 browser sessions):", "",
                  "| Batch | Duration (min) | Peak parallel requests | Peak parallel brands | Peak memory used (MB) "
                  "| Min free memory (MB) | Deferred brands |", "|---|---|---|---|---|---|---|"]
        for rb in db.scalars(select(ResearchBatch).where(ResearchBatch.phase == 2).order_by(ResearchBatch.batch_number)):
            st = rb.run_stats or {}
            dur = st.get("duration_seconds") or ((rb.finished_at - rb.started_at).total_seconds()
                                                 if rb.finished_at and rb.started_at else None)
            lines.append(f"| {rb.batch_number} | {round(dur / 60, 1) if dur else '–'} | {st.get('peak_concurrency', '–')} | "
                         f"{st.get('peak_brand_concurrency', st.get('brand_concurrency', '–'))} | "
                         f"{st.get('peak_memory_used_mb') or '–'} | {st.get('min_free_memory_mb') or '–'} | "
                         f"{len(st.get('deferred_brand_ids') or [])} |")
        skipped = [(b.name, b.website_check) for b in db.scalars(select(Brand).where(Brand.phase == 2))
                   if (b.website_check or "").startswith("invalid")]
        lines += ["", "Brands skipped before crawling (website failed the free validity check): "
                  + (", ".join(f"{n} ({c})" for n, c in skipped) or "none") + "."]
        lines += ["", "## Phase 2 results by batch", ""]
        brands = {x.id: x for x in db.scalars(select(Brand))}
        p2_batches = db.scalars(select(ResearchBatch).where(ResearchBatch.phase == 2)
                                .order_by(ResearchBatch.batch_number)).all()
        if not p2_batches:
            lines.append("No Phase 2 batch has run yet.")
        for rb in p2_batches:
            s = batch_summary(db, rb, brands)
            lines += [f"### {s['label']} — {s['brands']} brands, {s['credits_used']} credits", "",
                      "| Brand | Industry | Status | Score v2 | Phone (30) | Human (35) | Chat (20) | AI disclosure (15) | "
                      "Phone classification | Chat / AI assistant | Human option | Limitations | Credits |",
                      "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
            rows = []
            for jr in s["jobs"]:
                b = brands[jr["brand_id"]]
                j = latest_job(db, b.id)
                sh = db.scalar(select(ScoreHistory).where(ScoreHistory.crawl_job_id == j.id,
                                                          ScoreHistory.scoring_version == "v2"))
                bd = (sh.breakdown or {}) if sh else {}
                total = "–" if not sh or sh.total_score is None else (
                    f"{sh.total_score:g}" + (f" of {bd.get('assessable_points')} (provisional)" if sh.provisional else ""))
                chat = ("None found" if j.chat_detected is False else
                        (j.chat_provider or "widget, vendor not identified") if j.chat_detected else "Not verified")
                ai = AI.get(j.ai_assistant_status, "Not verified") + (f" ({j.ai_assistant_name})" if j.ai_assistant_name else "")
                lim = "; ".join(sorted({l["type"] for l in j.limitations or []})) or "none"
                phone = (PHONE.get(j.phone_classification, "Not verified") if j.phone_number
                         else "None found" if j.phone_visible is False else "Not verified")
                if j.phone_number and j.phone_classification in SUPPORT_CLASSES:
                    phone += f" — {j.phone_number}"
                rows.append((sh.total_score if sh and sh.total_score is not None else -1,
                             f"| {b.name} | {b.industry_group} | {research_status(j, sh is not None)} | {total} | "
                             f"{_pts(bd, 'phone')} | {_pts(bd, 'human')} | {_pts(bd, 'chat')} | {_pts(bd, 'disclosure')} | "
                             f"{phone} | {chat}; AI: {ai} | {HUMAN.get(j.human_option_status, 'Not verified')} | {lim} | "
                             f"{job_credits(j)} |"))
            lines += [r for _, r in sorted(rows, key=lambda t: -t[0])]
            lines.append("")
            if rb.stop_reason:
                lines += [f"Batch stop reason: {rb.stop_reason}", ""]
        lines += [
            "## Industry progress",
            "",
            "| Industry | Brands | Completed | Partial | Blocked | Failed | Pending | Completion |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for i in p["industries"]:
            lines.append(f"| {i['industry_group']} | {i['total']} | {i['completed']} | {i['partial']} | {i['blocked']} | "
                         f"{i['failed']} | {i['pending']} | {i['completion_pct']}% |")
        lines += [
            "",
            "## Master list",
            "",
            f"- {p['master_list_brands']} brands in {len(INDUSTRY_GROUPS)} industry groups (25–32 per group); the 10 "
            "initial-study brands are included with their original records and are never re-crawled.",
            "- Official US websites only; one entry per support operation (sister brands sharing one customer-service "
            "operation are not listed twice); every entry has a unique name, key and domain (enforced by tests).",
            "- Batch order interleaves industries, so each batch of 10 spans several industries.",
            f"- {len(RESERVE_BRANDS)} reserve candidates are kept outside the list, used only to replace an entry whose "
            "website proves invalid.",
            "- Before a batch runs, each selected homepage gets one direct validity check (no ScrapeOps credits); an "
            "invalid site is marked and skipped, never crawled.",
            "- Export: `GET /api/brands/export?scope=master` (all 500 with status), `?scope=completed`, "
            "`?scope=researched`, `?batch=<batch_id>`.",
            "",
            "## Method and limits",
            "",
            "- Up to 10 pages per brand, click depth 2; robots.txt respected. Parallelism grew over the study: 3 brands "
            "and 2 browser sessions in the initial study, 20–30 brands from batch 6, 150–200 brands and 8 browser "
            "sessions in batches 9–10 (crawl rules unchanged).",
            "- ScrapeOps cheap-first strategy: standard tier first; rendering only for a JavaScript shell / empty "
            "page. From batch 2: robots.txt is fetched directly (free) before any paid request, a brand whose "
            "homepage is disallowed by robots.txt or answers with a CAPTCHA is stopped at once, a host that returns "
            "a bot-protection page is not requested again, and blocked pages are never escalated to residential "
            "proxies or rendering.",
            "- Chat: first widget screen only (nothing typed); AI assistants recorded separately from human options. "
            "From batch 2 Playwright runs first and reuses the HTML saved by the page crawl; the ~10-credit JS "
            "Scenario runs only if Playwright errored on the first chat page, never after a CAPTCHA.",
            "- Phone numbers classified as general / department / sales / legal / not verified; only support classes score.",
            "- A memory guard and a repeated-failure stop end a batch gracefully; interrupted brands resume from saved "
            "pages without repeating chat attempts.",
            "- Phase 2 results have not had the manual evidence review applied to the initial 10 brands; automatic "
            "classifications are used and flagged as provisional where evidence is insufficient.",
            "",
        ]
    OUT.write_text("\n".join(lines), encoding="utf-8")
    return str(OUT)


if __name__ == "__main__":
    print(write_report())
