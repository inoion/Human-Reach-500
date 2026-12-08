"""Reusable async client for the ScrapeOps Proxy API Aggregator.

Docs: https://scrapeops.io/docs/web-scraping-proxy-api-aggregator/quickstart/

Behaviour summary (from the docs):
- GET https://proxy.scrapeops.io/v1/?api_key=...&url=<urlencoded>&...
- Billed: 200, 404.  Not billed: 400 (bad params), 401 (out of credits),
  403 (bad key), 429 (concurrency limit), 500 (gave up after ~2 min).
- Client timeout should be >= 120 s because ScrapeOps retries upstream.
- js_scenario = URL-encoded JSON {"instructions": [...]}; it implies render_js.
- Approx credit costs: standard 1, render_js 10, residential 10,
  residential+render_js 25. No per-response cost header is documented, so
  costs here are *estimates*; true usage comes from the account usage endpoint.

Cost policy: requests start at the cheapest tier and escalate only when the
content assessment shows the cheaper tier failed (JS shell, block page, ...).
The tier that worked is remembered per domain so later pages skip failed tiers.
"""
from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import random
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Awaitable, Callable
from urllib.parse import quote, urlsplit

import httpx

from app.core.config import DATA_DIR, Settings, get_settings
from app.core.logging import redact, register_secret
from app.scraping.content import Assessment, ContentQuality, assess_html
from app.scraping.limits import AdaptiveLimiter, DomainLimiter

log = logging.getLogger("humanreach.scrapeops")


# --------------------------------------------------------------------------- errors
class ScrapeOpsError(Exception):
    """Base error. Messages are always passed through `redact`."""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(redact(message))
        self.status_code = status_code


class ScrapeOpsConfigError(ScrapeOpsError):
    pass


class ScrapeOpsAuthError(ScrapeOpsError):          # 403
    pass


class ScrapeOpsCreditsExhausted(ScrapeOpsError):   # 401
    pass


class ScrapeOpsBadRequest(ScrapeOpsError):         # 400
    pass


class ScrapeOpsRequestFailed(ScrapeOpsError):      # retries exhausted
    pass


class CreditBudgetExceeded(Exception):
    """A request was refused *before* it was sent because it would exceed a credit budget."""

    def __init__(self, scope: str, spent: int, limit: int, needed: int):
        super().__init__(f"credit budget reached: {scope} ({spent} of {limit} credits used; next request "
                         f"needs ~{needed}); request not sent")
        self.scope, self.spent, self.limit, self.needed = scope, spent, limit, needed


# --------------------------------------------------------------------------- credit meters
@dataclass
class CreditMeter:
    """Credits spent by one brand (or other scope). Set per brand task via `brand_meter`."""
    name: str
    limit: int | None
    spent: int = 0
    requests: int = 0
    by_type: dict[str, int] = field(default_factory=dict)
    refused: int = 0
    reserved: int = 0          # expected cost of requests in flight (parallel page fetches)

    def remaining(self) -> int | None:
        return None if self.limit is None else max(0, self.limit - self.spent - self.reserved)

    def check(self, needed: int) -> None:
        """Refuse, or reserve `needed` credits until the request finishes (see release)."""
        if self.limit is not None and self.spent + self.reserved + needed > self.limit:
            self.refused += 1
            raise CreditBudgetExceeded(self.name if self.name.startswith("batch") else f"brand ({self.name})",
                                       self.spent + self.reserved, self.limit, needed)
        self.reserved += needed

    def release(self, needed: int) -> None:
        self.reserved = max(0, self.reserved - needed)

    def add(self, rtype: str, credits: int) -> None:
        self.spent += credits
        self.requests += 1
        self.by_type[rtype] = self.by_type.get(rtype, 0) + credits


brand_meter: contextvars.ContextVar[CreditMeter | None] = contextvars.ContextVar("brand_meter", default=None)
CREDIT_LOG = DATA_DIR / "logs" / "credits.jsonl"


def request_type(purpose: str, render_js: bool, residential: bool) -> str:
    """e.g. page:standard, page:render, chat_page:residential, chat_js_scenario:render, robots:standard."""
    tier = ("residential_render" if render_js and residential else "render" if render_js
            else "residential" if residential else "standard")
    return f"{purpose}:{tier}"


# --------------------------------------------------------------------------- tiers
class Tier(str, Enum):
    STANDARD = "standard"
    RENDER = "render"
    RESIDENTIAL = "residential"
    RESIDENTIAL_RENDER = "residential_render"


TIER_FLAGS: dict[Tier, dict[str, bool]] = {
    Tier.STANDARD: {"render_js": False, "residential": False},
    Tier.RENDER: {"render_js": True, "residential": False},
    Tier.RESIDENTIAL: {"render_js": False, "residential": True},
    Tier.RESIDENTIAL_RENDER: {"render_js": True, "residential": True},
}
TIER_ORDER = [Tier.STANDARD, Tier.RENDER, Tier.RESIDENTIAL, Tier.RESIDENTIAL_RENDER]


def estimate_credits(render_js: bool, residential: bool) -> int:
    if render_js and residential:
        return 25
    if render_js or residential:
        return 10
    return 1


# --------------------------------------------------------------------------- js scenario
JS_SCENARIO_COMMANDS = {
    "wait": int,                   # milliseconds
    "wait_for": str,               # CSS selector
    "wait_for_and_click": str,     # CSS selector
    "click": str,                  # CSS selector
    "scroll_x": int,               # pixels
    "scroll_y": int,               # pixels
    "fill": list,                  # [selector, value]
    "evaluate": str,               # JS code
}


def build_js_scenario(instructions: list[dict[str, Any]]) -> str:
    """Validate instructions and return the JSON string (not yet URL-encoded)."""
    if not instructions:
        raise ValueError("js_scenario needs at least one instruction")
    for i, step in enumerate(instructions):
        if not isinstance(step, dict) or len(step) != 1:
            raise ValueError(f"instruction {i} must be a single-key object, got {step!r}")
        (cmd, val), = step.items()
        expected = JS_SCENARIO_COMMANDS.get(cmd)
        if expected is None:
            raise ValueError(f"unsupported js_scenario command {cmd!r}")
        if not isinstance(val, expected) or (expected is int and isinstance(val, bool)):
            raise ValueError(f"{cmd} expects {expected.__name__}, got {type(val).__name__}")
        if cmd == "fill" and (len(val) != 2 or not all(isinstance(v, str) for v in val)):
            raise ValueError("fill expects [selector, value]")
    return json.dumps({"instructions": instructions}, separators=(",", ":"))


# --------------------------------------------------------------------------- results
@dataclass
class RequestLog:
    """One API call. Contains no secrets."""
    target_url: str
    tier: str | None
    params: dict[str, str]
    status_code: int | None
    attempt: int
    elapsed_ms: int
    estimated_credits: int
    reported_credits: int | None   # from the `sops_api_credits` response header
    error: str | None
    at: str
    request_type: str = "page:standard"
    brand: str | None = None

    @property
    def credits_used(self) -> int:
        return self.reported_credits if self.reported_credits is not None else self.estimated_credits


@dataclass
class FetchResult:
    url: str
    status_code: int | None
    html: str | None
    tier: Tier | None
    render_js: bool
    residential: bool
    assessment: Assessment | None
    attempts: int
    elapsed_ms: int
    estimated_credits: int
    reported_credits: int | None = None
    tiers_tried: list[str] = field(default_factory=list)
    error: str | None = None
    fetched_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    @property
    def ok(self) -> bool:
        return self.status_code == 200 and self.assessment is not None and self.assessment.ok

    @property
    def credits_used(self) -> int:
        """Actual credits when ScrapeOps reported them, otherwise our estimate."""
        return self.reported_credits if self.reported_credits is not None else self.estimated_credits

    def summary(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "ok": self.ok,
            "status_code": self.status_code,
            "tier": self.tier.value if self.tier else None,
            "tiers_tried": self.tiers_tried,
            "quality": self.assessment.quality.value if self.assessment else None,
            "quality_reason": self.assessment.reason if self.assessment else None,
            "title": self.assessment.title if self.assessment else None,
            "visible_text_chars": self.assessment.visible_text_chars if self.assessment else None,
            "link_count": self.assessment.link_count if self.assessment else None,
            "attempts": self.attempts,
            "elapsed_ms": self.elapsed_ms,
            "estimated_credits": self.estimated_credits,
            "reported_credits": self.reported_credits,
            "credits_used": self.credits_used,
            "error": self.error,
            "fetched_at": self.fetched_at,
        }


RETRYABLE_STATUS = {429, 500, 502, 503, 504}
BILLED_STATUS = {200, 404}


# --------------------------------------------------------------------------- client
class ScrapeOpsClient:
    def __init__(
        self,
        settings: Settings | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        backoff_base: float = 2.0,
    ):
        self.settings = settings or get_settings()
        self._key = self.settings.scrapeops_api_key.get_secret_value().strip()
        register_secret(self._key)
        # httpx defaults to 100 pooled connections; size the pool for the full plan concurrency so the
        # pool never becomes a hidden second limit below the adaptive limiter.
        pool = max(1, self.settings.scrapeops_concurrency_max) + 10
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(self.settings.scrapeops_timeout_seconds, connect=20.0, pool=None),
            limits=httpx.Limits(max_connections=pool, max_keepalive_connections=pool),
            transport=transport,
            follow_redirects=True,
        )
        self._sleep = sleep
        self._backoff_base = backoff_base
        self.request_log: list[RequestLog] = []
        self.domain_tier: dict[str, Tier] = {}
        self.limiter = AdaptiveLimiter(self.settings.scrapeops_concurrency_start,
                                       self.settings.scrapeops_concurrency_max)
        self.domains = DomainLimiter(self.settings.per_domain_concurrency)
        # Learned price multiplier per host (e.g. Google domains bill ~10x for a standard request).
        self.domain_price: dict[str, float] = {}
        self.consecutive_errors = 0
        self.credit_log_path = CREDIT_LOG
        # Hard batch-level meter (set by the batch runner). Held on the client, not in a context
        # variable, because Playwright route callbacks run outside the brand's task.
        self.batch_meter: CreditMeter | None = None

    # -- lifecycle
    async def __aenter__(self) -> "ScrapeOpsClient":
        return self

    async def __aexit__(self, *exc) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    # -- helpers
    def _require_key(self) -> None:
        if not self._key:
            raise ScrapeOpsConfigError("SCRAPEOPS_API_KEY is not set (add it to the project .env file)")

    def recent_failure_rate(self, n: int = 40) -> float:
        """Share of the last n requests that got no billed answer (0.0 until 10 requests were made)."""
        logs = self.request_log[-n:]
        if len(logs) < 10:
            return 0.0
        return sum(1 for l in logs if l.status_code not in BILLED_STATUS) / len(logs)

    @property
    def total_credits_used(self) -> int:
        """Reported credits where available, estimates otherwise."""
        return sum(r.credits_used for r in self.request_log)

    def _build_url(self, params: dict[str, str]) -> str:
        # Percent-encode every value (safe='') as the docs do for `url` and `js_scenario`.
        qs = "&".join(f"{k}={quote(str(v), safe='')}" for k, v in params.items())
        return f"{self.settings.scrapeops_proxy_url}?{qs}"

    @staticmethod
    def _reported_credits(resp: httpx.Response) -> int | None:
        # Observed live (not in the docs): ScrapeOps returns `sops_api_credits: <n>` per response.
        raw = resp.headers.get("sops_api_credits")
        if raw is None:
            return None
        try:
            return int(float(raw))
        except ValueError:
            return None

    # -- core request
    async def fetch(
        self,
        url: str,
        *,
        render_js: bool = False,
        residential: bool = False,
        country: str | None = None,
        js_scenario: list[dict[str, Any]] | None = None,
        extra_params: dict[str, str] | None = None,
        tier: Tier | None = None,
        purpose: str = "page",
    ) -> FetchResult:
        """Single fetch at a fixed configuration, with retries on transient errors.

        Raises CreditBudgetExceeded (before sending) when the current brand's meter cannot afford it."""
        self._require_key()
        if js_scenario:
            render_js = True  # scenario implies headless browser
        params: dict[str, str] = {"api_key": self._key, "url": url}
        country = country if country is not None else self.settings.scrapeops_country
        if country:
            params["country"] = country
        if render_js:
            params["render_js"] = "true"
        if residential:
            params["residential"] = "true"
        if js_scenario:
            params["js_scenario"] = build_js_scenario(js_scenario)
        if extra_params:
            params.update({k: str(v) for k, v in extra_params.items() if k != "api_key"})

        safe_params = {k: v for k, v in params.items() if k != "api_key"}
        credits_each = estimate_credits(render_js, residential)
        host = urlsplit(url).netloc.lower()
        rtype = request_type(purpose, render_js, residential)   # callers name the purpose (page, robots, ...)
        meter = brand_meter.get()
        expected = max(credits_each, int(round(credits_each * self.domain_price.get(host, 1.0))))
        batch = self.batch_meter
        # Reserve in both meters atomically (no await in between): parallel requests can never overspend.
        if meter is not None:
            meter.check(expected)
        if batch is not None:
            try:
                batch.check(expected)
            except CreditBudgetExceeded:
                if meter is not None:
                    meter.release(expected)
                raise
        try:
            return await self._fetch_attempts(url, params, safe_params, tier, credits_each, host, rtype,
                                              render_js, residential)
        finally:
            if meter is not None:
                meter.release(expected)
            if batch is not None:
                batch.release(expected)

    async def _fetch_attempts(self, url, params, safe_params, tier, credits_each, host, rtype,
                              render_js, residential) -> FetchResult:
        started = time.monotonic()
        last_error: str | None = None
        max_attempts = 1 + max(0, self.settings.scrapeops_max_retries)

        for attempt in range(1, max_attempts + 1):
            t0 = time.monotonic()
            status: int | None = None
            try:
                async with self.domains.sem(urlsplit(url).netloc), self.limiter.slot():
                    resp = await self._client.get(self._build_url(params))
                status = resp.status_code
                self.limiter.record(status in BILLED_STATUS, throttled=status == 429)
                billed = credits_each if status in BILLED_STATUS else 0
                reported = self._reported_credits(resp)
                if status in BILLED_STATUS and reported is not None and reported > credits_each:
                    self.domain_price[host] = reported / credits_each   # premium-priced domain
                self._record(url, tier, safe_params, status, attempt, t0, billed, reported, None, rtype)

                if status in BILLED_STATUS:
                    html = resp.text
                    assessment = assess_html(html, status)
                    log.info("fetch %s tier=%s status=%s quality=%s credits=%s%s attempt=%s",
                             url, tier.value if tier else "-", status, assessment.quality.value,
                             reported if reported is not None else billed,
                             "" if reported is not None else " (est)", attempt)
                    return FetchResult(
                        url=url, status_code=status, html=html, tier=tier,
                        render_js=render_js, residential=residential, assessment=assessment,
                        attempts=attempt, elapsed_ms=int((time.monotonic() - started) * 1000),
                        estimated_credits=billed, reported_credits=reported,
                    )
                if status == 400:
                    raise ScrapeOpsBadRequest(f"ScrapeOps rejected request parameters (400): {resp.text[:300]}", 400)
                if status == 401:
                    raise ScrapeOpsCreditsExhausted("ScrapeOps account has no API credits left (401)", 401)
                if status == 403:
                    raise ScrapeOpsAuthError("ScrapeOps API key invalid/missing or email not validated (403)", 403)
                last_error = f"HTTP {status}: {resp.text[:200]}"
                if status not in RETRYABLE_STATUS:
                    break
                # 500 = ScrapeOps already retried upstream for ~2 minutes: one more try at most.
                if status == 500 and attempt >= 2:
                    break
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                self.limiter.record(False)
                self._record(url, tier, safe_params, None, attempt, t0, 0, None, last_error, rtype)

            if attempt < max_attempts:
                delay = self._backoff_base * (2 ** (attempt - 1)) + random.uniform(0, 0.5)
                log.warning("fetch %s attempt %s failed (%s); retrying in %.1fs",
                            url, attempt, redact(last_error or ""), delay)
                await self._sleep(delay)

        msg = redact(last_error or "unknown error")
        log.error("fetch %s failed after %s attempts: %s", url, attempt, msg)
        return FetchResult(
            url=url, status_code=status, html=None, tier=tier, render_js=render_js,
            residential=residential, assessment=None, attempts=attempt,
            elapsed_ms=int((time.monotonic() - started) * 1000), estimated_credits=0, error=msg,
        )

    def _record(self, url, tier, params, status, attempt, t0, credits, reported, error,
                rtype: str = "page:standard") -> None:
        meter = brand_meter.get()
        rec = RequestLog(
            target_url=url, tier=tier.value if tier else None, params=params,
            status_code=status, attempt=attempt,
            elapsed_ms=int((time.monotonic() - t0) * 1000), estimated_credits=credits,
            reported_credits=reported, error=redact(error) if error else None,
            at=datetime.now(timezone.utc).isoformat(), request_type=rtype,
            brand=meter.name if meter else None,
        )
        self.request_log.append(rec)
        self.consecutive_errors = 0 if status in BILLED_STATUS else self.consecutive_errors + 1
        if meter is not None:
            meter.add(rtype, rec.credits_used)
        if self.batch_meter is not None:
            self.batch_meter.add(rtype, rec.credits_used)
        self._append_credit_log(rec)

    def _append_credit_log(self, rec: RequestLog) -> None:
        """Incremental per-request credit log (JSON lines; never contains the API key)."""
        if self.credit_log_path is None:
            return
        try:
            self.credit_log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.credit_log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"at": rec.at, "brand": rec.brand, "type": rec.request_type,
                                     "status": rec.status_code, "credits": rec.credits_used,
                                     "url": redact(rec.target_url)[:300]}) + "\n")
        except OSError:
            pass

    # -- cost-aware escalation
    def allowed_tiers(self, max_tier: Tier = Tier.RESIDENTIAL_RENDER) -> list[Tier]:
        tiers = TIER_ORDER[: TIER_ORDER.index(max_tier) + 1]
        if not self.settings.scrapeops_residential:
            tiers = [t for t in tiers if not TIER_FLAGS[t]["residential"]]
        return tiers

    @staticmethod
    def next_tier(current: Tier, quality: ContentQuality | None, allowed: list[Tier]) -> Tier | None:
        """Pick the cheapest useful next tier given why the current one failed."""
        if quality in (ContentQuality.OK, ContentQuality.NOT_FOUND):
            return None
        if quality is ContentQuality.BLOCKED:
            # CAPTCHA / bot protection is an access restriction: record it and stop. Escalating to
            # residential or rendering would be an attempt to get around it (and cost 10-25 credits).
            return None
        if quality in (ContentQuality.JS_REQUIRED, ContentQuality.EMPTY):
            order = [Tier.RENDER]          # rendering is justified only for a JS shell / empty page
        else:
            # Request failed outright (ScrapeOps already retried upstream): no paid escalation through
            # every tier; one residential attempt only when explicitly enabled.
            order = [Tier.RESIDENTIAL]
        cur_idx = TIER_ORDER.index(current)
        for t in order:
            if t in allowed and TIER_ORDER.index(t) > cur_idx:
                return t
        return None

    async def fetch_smart(
        self,
        url: str,
        *,
        max_tier: Tier = Tier.RESIDENTIAL_RENDER,
        js_scenario: list[dict[str, Any]] | None = None,
        purpose: str = "page",
    ) -> FetchResult:
        """Fetch starting at the cheapest tier known to work for this domain, escalating on failure."""
        allowed = self.allowed_tiers(max_tier)
        domain = urlsplit(url).netloc.lower()
        tier = self.domain_tier.get(domain, allowed[0])
        if tier not in allowed:
            tier = allowed[0]
        if js_scenario and not TIER_FLAGS[tier]["render_js"]:
            tier = next((t for t in allowed if TIER_FLAGS[t]["render_js"] and
                         TIER_ORDER.index(t) >= TIER_ORDER.index(tier)), tier)

        tried: list[str] = []
        est_total = 0
        reported_parts: list[int | None] = []
        result: FetchResult | None = None
        while tier is not None:
            flags = TIER_FLAGS[tier]
            result = await self.fetch(url, tier=tier, js_scenario=js_scenario, purpose=purpose, **flags)
            tried.append(tier.value)
            est_total += result.estimated_credits
            # A failed fetch (no billed response) costs 0 and reports nothing.
            reported_parts.append(result.reported_credits if result.status_code in BILLED_STATUS else 0)
            quality = result.assessment.quality if result.assessment else None
            if result.ok:
                self.domain_tier[domain] = tier
                break
            nxt = self.next_tier(tier, quality, allowed)
            if nxt:
                log.info("escalating %s: %s -> %s (reason: %s)", url, tier.value, nxt.value,
                         result.assessment.reason if result.assessment else result.error)
            tier = nxt

        assert result is not None
        result.tiers_tried = tried
        result.estimated_credits = est_total
        result.reported_credits = (sum(p for p in reported_parts if p is not None)
                                   if all(p is not None for p in reported_parts) else None)
        return result

    # -- account
    async def get_account_usage(self) -> dict[str, Any]:
        """Account credit/concurrency usage from the ScrapeOps backend."""
        self._require_key()
        try:
            resp = await self._client.get(self.settings.scrapeops_usage_url,
                                          params={"api_key": self._key}, timeout=30.0)
        except httpx.HTTPError as exc:
            raise ScrapeOpsError(f"usage endpoint unreachable: {type(exc).__name__}: {exc}") from None
        if resp.status_code in (401, 403):
            raise ScrapeOpsAuthError(f"usage endpoint rejected API key ({resp.status_code})", resp.status_code)
        if resp.status_code != 200:
            raise ScrapeOpsError(f"usage endpoint returned {resp.status_code}: {resp.text[:200]}",
                                 resp.status_code)
        try:
            data = resp.json()
        except ValueError:
            raise ScrapeOpsError("usage endpoint returned non-JSON body") from None
        # Never echo anything that might contain the key.
        return {k: v for k, v in data.items() if "key" not in k.lower()} if isinstance(data, dict) else {"raw": data}
