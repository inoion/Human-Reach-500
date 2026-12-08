"""Stage C: chat-widget discovery and (read-only) interaction.

Two methods, cheapest first:
  1. ScrapeOps JS Scenario (render_js, ~10 credits): wait, run a script that records
     vendor globals / iframes and clicks a visible chat launcher, wait, record what appeared.
     Works when the widget renders into the page DOM; cannot see cross-origin iframes and
     cannot take screenshots.
  2. Playwright fallback through the ScrapeOps proxy port: loads the page, detects vendors
     from network requests + DOM + frames, clicks the launcher, screenshots before/after,
     reads text from every frame (incl. cross-origin widget iframes).

Hard safety rules (enforced in code):
  - never type, fill, or submit anything; never press Enter
  - never click options that would contact a human, call, sign in, buy or send
  - at most MAX_WIDGET_CLICKS launcher clicks per page
  - a human-support option is recorded when it becomes *visible*; the click that would
    select it is counted (+1) but never performed
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from app.chat.proxy import playwright_proxy
from app.core.config import Settings, get_settings
from app.core.logging import redact
from app.scraping.content import ContentQuality, assess_html
from app.scraping.extract import detect_vendors, find_ai_disclosures, find_human_options, in_scope, normalize_url
from app.scraping.scrapeops_client import (CreditBudgetExceeded, ScrapeOpsClient, ScrapeOpsError, Tier,
                                           brand_meter)

log = logging.getLogger("humanreach.chat")

MAX_WIDGET_CLICKS = 2
UNSAFE_LABEL = re.compile(
    r"sign ?in|log ?in|log ?on|submit|send|call|dial|buy|checkout|purchase|subscribe|join|order|pay\b|"
    r"agent|representative|human|person|associate|specialist|advisor", re.I)
LAUNCHER_LABEL = re.compile(
    r"\b(chat with us|chat now|live chat|start (a )?chat|chat online|chat support|message us|open chat|"
    r"chat with (an? )?(assistant|virtual assistant)|ask (our )?(virtual )?assistant|need help\? chat|chat)\b", re.I)
AUTH_WALL = re.compile(r"\b(sign in|log in|signin|login)\b.{0,60}\b(chat|continue|to (get|start))\b|"
                       r"\bplease (sign|log) in\b|/signin|/login|/ap/signin", re.I)

VENDOR_GLOBALS = {
    "lpTag": "LivePerson", "embedded_svc": "Salesforce", "embeddedservice_bootstrap": "Salesforce",
    "Intercom": "Intercom", "zE": "Zendesk", "$zopim": "Zendesk", "adaEmbed": "Ada", "drift": "Drift",
    "Genesys": "Genesys", "_genesys": "Genesys", "sprChat": "Sprinklr", "Kustomer": "Kustomer",
    "fcWidget": "Freshchat", "Inq": "Nuance", "inqSiteID": "Nuance", "NuanceChat": "Nuance",
    "HubSpotConversations": "HubSpot", "egainDockChat": "eGain", "Microsoft_Omnichannel_LCWidget":
    "Microsoft Dynamics 365", "AmazonConnectChat": "Amazon Connect", "connect": None,
    "asappChat": "ASAPP", "ASAPP": "ASAPP", "Quiq": "Quiq", "sm": None,
}
VENDOR_SELECTORS = [
    ".LPMcontainer", "[data-lp-event='click']", ".embeddedServiceHelpButton button", "button.helpButtonEnabled",
    ".embeddedMessagingConversationButton", ".intercom-launcher", "iframe#launcher", "#ada-button-frame",
    "button#ada-button", ".cx-webchat-chat-button", ".genesys-mxg-launcher", "#spr-chat__trigger-button",
    "#drift-widget-container iframe", "#asappChatSDKBadge", "#lcw-button",
]
BLOCK_TYPES = {"image", "font", "media"}
CHALLENGE_RE = re.compile(
    r"press (?:&|and) hold|confirm (?:that )?you(?:'|’)?re (?:a )?human|verify you are (?:a )?human|"
    r"are you a robot|robot or human|px-captcha|captcha-delivery|checking your browser|"
    r"access to this page has been denied|unusual traffic", re.I)
CHAT_CONTENT_RE = re.compile(
    r"\bchat\b|message|type (?:your|a) |assistant|agent|how can (?:we|i) help|welcome|send|conversation|"
    r"representative|start(?:ed)? (?:a )?chat|minimi[sz]e|end chat|\bai\b|virtual|\bbot\b|help with|"
    r"(?:what|how) can (?:we|i) help|ask me|type (?:here|a message)|continue to chat", re.I)
TRACKERS = re.compile(
    r"doubleclick|google-analytics|googleadservices|facebook\.(net|com)|connect\.facebook|hotjar|bat\.bing|"
    r"quantserve|scorecardresearch|criteo|adnxs|taboola|outbrain|pinterest|tiktok|snapchat|demdex|"
    r"omtrdc|nr-data|newrelic|quantummetric|contentsquare|fullstory|sessioncam|clarity\.ms|adsrvr|"
    r"rubiconproject|pubmatic|amazon-adsystem|yahoo\.com/|everesttech|tvsquared|moatads|branch\.io", re.I)

# ---------------------------------------------------------------- JS used in both methods
FIND_LAUNCHER_JS = r"""
(args) => {
  const [rxSrc, badSrc, selectors] = args;
  const rx = new RegExp(rxSrc, 'i'), bad = new RegExp(badSrc, 'i');
  const vis = (e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
    return r.width > 4 && r.height > 4 && s.visibility !== 'hidden' && s.display !== 'none'; };
  document.querySelectorAll('[data-hr-launcher]').forEach(e => e.removeAttribute('data-hr-launcher'));
  for (const sel of selectors) {
    for (const e of document.querySelectorAll(sel)) {
      if (vis(e)) { e.setAttribute('data-hr-launcher', '1');
        return {label: (e.innerText || e.getAttribute('aria-label') || e.title || sel).trim().slice(0, 120), via: 'selector:' + sel}; }
    }
  }
  const els = document.querySelectorAll('button, a, [role=button]');
  for (const e of els) {
    const label = [(e.innerText || ''), e.getAttribute('aria-label') || '', e.title || ''].join(' ').replace(/\s+/g, ' ').trim();
    if (!label || label.length > 45 || !rx.test(label) || bad.test(label) || /chatham|chattanooga|chateau/i.test(label)) continue;
    const href = e.getAttribute && e.getAttribute('href');
    if (href && /^(tel:|mailto:)/i.test(href)) continue;
    if (!vis(e)) continue;
    e.setAttribute('data-hr-launcher', '1');
    return {label: label.slice(0, 120), via: 'text', href: href || null};
  }
  return null;
}
"""

SCENARIO_BEFORE_JS = r"""(function(){try{
var G=%s,R={globals:[],iframes:[],launcher:null,clicked:false};
for(var k in G){try{if(window[k]&&G[k])R.globals.push(G[k]+':'+k)}catch(e){}}
document.querySelectorAll('iframe').forEach(function(f){R.iframes.push(((f.src||'').slice(0,160))+'|'+(f.title||'')+'|'+(f.id||''))});
window.__hrBefore=(document.body.innerText||'');
var rx=new RegExp(%s,'i'),bad=new RegExp(%s,'i');
var els=document.querySelectorAll('button,a,[role=button]');
for(var i=0;i<els.length;i++){var e=els[i];var t=((e.innerText||'')+' '+(e.getAttribute('aria-label')||'')+' '+(e.title||'')).replace(/\s+/g,' ').trim();
if(t.length>80||!rx.test(t)||bad.test(t))continue;var h=e.getAttribute('href')||'';if(h&&!/^#|^javascript/i.test(h))continue;
var r=e.getBoundingClientRect();if(r.width<4||r.height<4)continue;R.launcher=t.slice(0,100);e.click();R.clicked=true;break;}
var d=document.createElement('div');d.id='hr-before';d.style.display='none';d.setAttribute('data-json',JSON.stringify(R));document.body.appendChild(d);
}catch(err){}})();"""

SCENARIO_AFTER_JS = r"""(function(){try{
var R={iframes:[],newText:''};
document.querySelectorAll('iframe').forEach(function(f){R.iframes.push(((f.src||'').slice(0,160))+'|'+(f.title||'')+'|'+(f.id||''))});
var b=(window.__hrBefore||'').split('\n'),seen={};b.forEach(function(l){seen[l.trim()]=1});
R.newText=(document.body.innerText||'').split('\n').map(function(l){return l.trim()}).filter(function(l){return l&&!seen[l]}).join('\n').slice(0,4000);
var d=document.createElement('div');d.id='hr-after';d.style.display='none';d.setAttribute('data-json',JSON.stringify(R));document.body.appendChild(d);
}catch(err){}})();"""


@dataclass
class ChatResult:
    page_url: str
    method: str
    status: str                       # opened|auth_required|launcher_not_found|no_chat_detected|failed|blocked|not_attempted
    provider: str | None = None
    detection_method: str | None = None
    launcher: str | None = None
    widget_clicks: int | None = None
    steps: list[dict] = field(default_factory=list)
    visible_options: list[str] = field(default_factory=list)
    widget_text: str = ""
    human_option_text: str | None = None
    ai_disclosure_text: str | None = None
    screenshots: list[str] = field(default_factory=list)
    failure_reason: str | None = None
    credits: int = 0
    credits_estimated: bool = False
    proxied_requests: int = 0
    vendors: dict[str, str] = field(default_factory=dict)
    prechat_form: bool = False


def _pick_provider(vendors: dict[str, str]) -> str | None:
    return ", ".join(sorted(vendors)) if vendors else None


def _analyze_widget_text(res: ChatResult) -> None:
    h = find_human_options(res.widget_text)
    a = find_ai_disclosures(res.widget_text)
    res.human_option_text = h[0].snippet if h else None
    res.ai_disclosure_text = a[0].snippet if a else None


# ====================================================================== method 1: JS scenario
async def run_js_scenario(client: ScrapeOpsClient, url: str) -> ChatResult:
    rxs = json.dumps(LAUNCHER_LABEL.pattern)
    bad = json.dumps(UNSAFE_LABEL.pattern)
    before = SCENARIO_BEFORE_JS % (json.dumps({k: v for k, v in VENDOR_GLOBALS.items() if v}), rxs, bad)
    steps = [{"wait": 5000}, {"scroll_y": 600}, {"wait": 1500}, {"evaluate": before},
             {"wait": 6000}, {"evaluate": SCENARIO_AFTER_JS}]
    res = ChatResult(page_url=url, method="js_scenario", status="failed")
    try:
        r = await client.fetch(url, js_scenario=steps, tier=Tier.RENDER, purpose="chat_js_scenario")
    except CreditBudgetExceeded as exc:
        res.status, res.failure_reason = "not_attempted", str(exc)
        return res
    except ScrapeOpsError as exc:
        res.failure_reason = f"js_scenario rejected: {exc}"
        return res
    res.credits = r.credits_used
    res.steps = [{"action": "load", "url": url, "render_js": True},
                 {"action": "js_scenario", "instructions": [list(s)[0] for s in steps]}]
    if not r.html or r.status_code != 200:
        res.failure_reason = r.error or f"HTTP {r.status_code}"
        return res
    if r.assessment and r.assessment.quality is ContentQuality.BLOCKED:
        res.status, res.failure_reason = "blocked", r.assessment.reason
        return res
    soup = BeautifulSoup(r.html, "lxml")
    b, a = soup.find(id="hr-before"), soup.find(id="hr-after")
    if not b:
        res.failure_reason = "scenario script did not run (no result marker in rendered HTML)"
        return res
    before = json.loads(b.get("data-json") or "{}")
    after = json.loads(a.get("data-json") or "{}") if a else {}
    res.vendors = detect_vendors(r.html + " " + " ".join(before.get("iframes", []) + after.get("iframes", [])))
    for g in before.get("globals", []):
        res.vendors.setdefault(g.split(":")[0], f"window.{g.split(':')[1]}")
    res.provider = _pick_provider(res.vendors)
    res.detection_method = "rendered_dom+globals" if res.vendors else None
    res.launcher = before.get("launcher")
    if not before.get("clicked"):
        res.status = "launcher_not_found" if res.vendors else "no_chat_detected"
        res.widget_clicks = 0
        return res
    res.widget_clicks = 1
    res.steps.append({"action": "click", "target": res.launcher})
    res.widget_text = after.get("newText", "")
    new_frames = set(after.get("iframes", [])) - set(before.get("iframes", []))
    if CHALLENGE_RE.search(res.widget_text):
        res.status, res.failure_reason = "blocked", "bot-verification challenge appeared after click; not bypassed"
        return res
    if AUTH_WALL.search(res.widget_text):
        res.status = "auth_required"
    elif CHAT_CONTENT_RE.search(res.widget_text):
        res.status = "opened"
    elif new_frames:
        res.status = "opened"
        res.failure_reason = ("widget opened in a cross-origin iframe; its contents are not visible to "
                              "JS Scenario (needs Playwright)")
    else:
        res.failure_reason = ("launcher clicked but no chat content identified"
                              + (f" (new page text: {res.widget_text[:120]!r})" if res.widget_text else ""))
    _analyze_widget_text(res)
    return res


# ====================================================================== method 2: Playwright
class PlaywrightChat:
    """One shared Chromium; one context per interaction. Proxy: ScrapeOps proxy port."""

    def __init__(self, settings: Settings | None = None, max_parallel: int | None = None):
        self.s = settings or get_settings()
        self._pw = None
        self._browser = None
        self.max_parallel = max(1, min(8, max_parallel or self.s.playwright_max_sessions))
        self._sem = asyncio.Semaphore(self.max_parallel)
        self.available: bool | None = None
        self.unavailable_reason: str | None = None

    @property
    def mode(self) -> str:
        return self.s.playwright_proxy.lower()

    async def start(self) -> bool:
        if self.mode not in ("hybrid", "scrapeops") or not self.s.scrapeops_configured:
            self.available, self.unavailable_reason = False, f"Playwright disabled (PLAYWRIGHT_PROXY={self.mode})"
            return False
        try:
            from playwright.async_api import async_playwright
            self._pw = await async_playwright().start()
            kw = {"headless": self.s.playwright_headless}
            if self.mode == "scrapeops":
                # Placeholder global proxy so per-context proxies work on all platforms.
                kw["proxy"] = {"server": "http://per-context"}
            self._browser = await self._pw.chromium.launch(**kw)
            self.available = True
        except Exception as exc:  # pragma: no cover - environment dependent
            self.available, self.unavailable_reason = False, redact(f"{type(exc).__name__}: {exc}")[:300]
        return bool(self.available)

    async def stop(self) -> None:
        if self._browser:
            await self._browser.close()
        if self._pw:
            await self._pw.stop()

    async def _frames_text(self, page) -> dict[str, str]:
        out = {}
        for i, fr in enumerate(page.frames):
            try:
                txt = await fr.evaluate("() => document.body ? document.body.innerText : ''")
            except Exception:
                continue
            out[f"{i}|{fr.url[:200]}"] = txt or ""
        return out

    async def _buttons(self, page) -> set[str]:
        js = """() => Array.from(document.querySelectorAll('button,[role=button],[role=option],[role=menuitem],a.quick-reply,.quick-reply'))
                 .filter(e => { const r = e.getBoundingClientRect(); return r.width > 2 && r.height > 2; })
                 .map(e => (e.innerText || e.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').trim())
                 .filter(t => t && t.length <= 80)"""
        out = set()
        for fr in page.frames:
            try:
                out |= set(await fr.evaluate(js))
            except Exception:
                pass
        return out

    async def _inputs_visible(self, page) -> int:
        n = 0
        for fr in page.frames[1:]:
            try:
                n += await fr.evaluate("""() => Array.from(document.querySelectorAll('input[type=text],input[type=email],input:not([type]),textarea'))
                    .filter(e => { const r = e.getBoundingClientRect(); return r.width > 2 && r.height > 2; }).length""")
            except Exception:
                pass
        return n

    async def _challenge(self, page) -> str | None:
        """Bot-verification overlay present? We record it and stop; never attempt to solve it."""
        texts = await self._frames_text(page)
        joined = " ".join(texts.values())[:20000]
        m = CHALLENGE_RE.search(joined) or CHALLENGE_RE.search(" ".join(f.url for f in page.frames))
        if not m:
            try:
                if await page.locator("#px-captcha, iframe[src*='captcha'], iframe[title*='challenge' i]").count():
                    return "bot-verification element present (captcha/challenge)"
            except Exception:
                pass
            return None
        return f"bot-verification challenge shown ({m.group(0)!r}); not bypassed"

    async def _find_launcher(self, page):
        args = [LAUNCHER_LABEL.pattern, UNSAFE_LABEL.pattern, VENDOR_SELECTORS]
        for fr in page.frames:
            try:
                found = await fr.evaluate(FIND_LAUNCHER_JS, args)
            except Exception:
                continue
            if found:
                return fr, found
        return None, None

    async def interact(self, url: str, page_depth: int | None, out_dir: Path, tag: str,
                       residential: bool = False, client: ScrapeOpsClient | None = None,
                       domain: str | None = None, saved_html: dict[str, Path] | None = None) -> ChatResult:
        """One Playwright check of a page. A CAPTCHA / bot check is recorded and the attempt stops: there
        is no retry through residential proxies. `saved_html` (normalized URL -> HTML file saved by the
        page crawl) lets the first load reuse the stored page instead of paying for it again."""
        res = ChatResult(page_url=url, method="playwright", status="failed")
        if not self.available:
            res.status, res.failure_reason = "not_attempted", self.unavailable_reason
            return res
        meter = brand_meter.get()
        async with self._sem:
            try:
                await self._interact(res, url, page_depth, out_dir, tag, residential, client, domain,
                                     saved_html or {}, meter)
            except Exception as exc:
                if (res.failure_reason or "").startswith("credit budget"):
                    res.status = "not_attempted"     # the page load was refused by the budget
                else:
                    res.failure_reason = redact(f"{type(exc).__name__}: {exc}")[:500]
                    log.warning("playwright interaction failed for %s: %s", url, res.failure_reason)
        return res

    async def _interact(self, res: ChatResult, url: str, page_depth: int | None, out_dir: Path, tag: str,
                        residential: bool, client: ScrapeOpsClient | None, domain: str | None,
                        saved_html: dict[str, Path] | None = None, meter=None) -> None:
        hybrid = self.mode == "hybrid"
        if hybrid and client is None:
            raise ValueError("hybrid mode needs a ScrapeOps client")
        ctx_kw = dict(viewport={"width": 1366, "height": 900}, locale="en-US")
        if not hybrid:
            ctx_kw.update(proxy=playwright_proxy(self.s, residential=residential), ignore_https_errors=True)
        ctx = await self._browser.new_context(**ctx_kw)
        req_urls: list[str] = []
        proxied = {"n": 0, "doc_credits": 0, "reused": 0}
        unused_saved = dict(saved_html or {})

        async def route(r):
            req = r.request
            u = req.url
            req_urls.append(u)
            if req.resource_type in BLOCK_TYPES or TRACKERS.search(u):
                return await r.abort()
            if hybrid and req.resource_type == "document" and req.method == "GET" and \
                    req.frame == page.main_frame and (domain is None or in_scope(u, domain)):
                saved = unused_saved.pop(normalize_url(u), None)
                if saved is not None and saved.exists():
                    # Same page the crawl fetched minutes ago: reuse the stored HTML (no credits).
                    proxied["reused"] += 1
                    return await r.fulfill(status=200, body=saved.read_text(encoding="utf-8", errors="ignore"),
                                           headers={"content-type": "text/html; charset=utf-8"})
                # Brand page HTML comes through the ScrapeOps Proxy API (real billed credits). Playwright
                # dispatches this callback outside the brand's task, so the brand's credit meter is re-set.
                tok = brand_meter.set(meter)
                try:
                    fr = await client.fetch(u, tier=Tier.RESIDENTIAL if residential else Tier.STANDARD,
                                            residential=residential, purpose="chat_page")
                except CreditBudgetExceeded as exc:
                    res.failure_reason = str(exc)
                    return await r.abort()
                finally:
                    brand_meter.reset(tok)
                proxied["n"] += 1
                proxied["doc_credits"] += fr.credits_used
                if fr.html is None:
                    return await r.abort()
                return await r.fulfill(status=fr.status_code or 200, body=fr.html,
                                       headers={"content-type": "text/html; charset=utf-8"})
            if not hybrid:
                proxied["n"] += 1
            await r.continue_()

        try:
            page = await ctx.new_page()
            await page.route("**/*", route)
            res.steps.append({"action": "load", "url": url, "mode": self.mode,
                              "proxy": "residential" if residential else "standard",
                              "html": "saved page from the crawl" if normalize_url(url) in unused_saved
                              else "fetched"})
            resp = await page.goto(url, wait_until="domcontentloaded", timeout=90_000)
            try:
                await page.wait_for_load_state("networkidle", timeout=15_000)
            except Exception:
                pass
            await page.wait_for_timeout(4000)
            html = await page.content()
            a = assess_html(html, resp.status if resp else 200)
            out_dir.mkdir(parents=True, exist_ok=True)
            shot = out_dir / f"chat_{tag}_1_loaded.png"
            await page.screenshot(path=str(shot))
            res.screenshots.append(str(shot))
            if a.quality is ContentQuality.BLOCKED:
                res.status, res.failure_reason = "blocked", a.reason
                return
            ch = await self._challenge(page)
            if ch:
                res.status, res.failure_reason = "blocked", ch
                res.steps.append({"action": "stop", "reason": ch})
                return
            if AUTH_WALL.search(page.url):
                res.status, res.failure_reason = "auth_required", f"page redirected to sign-in: {page.url[:200]}"
                return

            frame_urls = " ".join(f.url for f in page.frames)
            res.vendors = detect_vendors(" ".join(req_urls) + " " + frame_urls + " " + html)
            try:
                globs = await page.evaluate("(G) => Object.keys(G).filter(k => { try { return !!window[k] && G[k]; } catch(e) { return false; } }).map(k => G[k] + ':' + k)",
                                            {k: v for k, v in VENDOR_GLOBALS.items() if v})
            except Exception:
                globs = []
            for g in globs:
                res.vendors.setdefault(g.split(":")[0], f"window.{g.split(':')[1]}")
            res.provider = _pick_provider(res.vendors)
            res.detection_method = "network+dom+frames" if res.vendors else None

            before_text = await self._frames_text(page)
            before_lines = {l.strip() for t in before_text.values() for l in t.split("\n") if l.strip()}
            before_buttons = await self._buttons(page)
            before_frames = set(before_text)
            clicks = 0
            for _ in range(MAX_WIDGET_CLICKS):
                fr, found = await self._find_launcher(page)
                if not found:
                    break
                if UNSAFE_LABEL.search(found.get("label", "")):
                    break
                start_url = page.url
                loc = fr.locator("[data-hr-launcher='1']").first
                try:
                    await loc.click(timeout=8000)
                except Exception:
                    ch = await self._challenge(page)
                    if ch:
                        res.status, res.failure_reason = "blocked", ch
                        break
                    await loc.evaluate("e => e.click()")  # element obscured by a non-challenge overlay
                clicks += 1
                res.launcher = res.launcher or found.get("label")
                res.steps.append({"action": "click", "target": found.get("label"), "via": found.get("via"),
                                  "frame": fr.url[:150] if fr != page.main_frame else "main"})
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=10_000)
                except Exception:
                    pass
                await page.wait_for_timeout(7000)
                ch = await self._challenge(page)
                if ch:
                    res.status, res.failure_reason = "blocked", ch
                    break
                if AUTH_WALL.search(page.url):
                    res.status, res.failure_reason = "auth_required", f"launcher led to sign-in: {page.url[:200]}"
                    break
                if page.url != start_url:
                    # The "launcher" was a link to another page: re-baseline so that page's own
                    # content is never mistaken for a chat widget.
                    res.steps.append({"action": "navigated", "url": page.url[:300]})
                    before_text = await self._frames_text(page)
                    before_lines = {l.strip() for t in before_text.values() for l in t.split("\n") if l.strip()}
                    before_buttons = await self._buttons(page)
                    before_frames = set(before_text)
                    continue  # look for the real launcher on the new page
                break
            res.widget_clicks = clicks
            if res.status == "blocked":
                shot = out_dir / f"chat_{tag}_2_blocked.png"
                await page.screenshot(path=str(shot))
                res.screenshots.append(str(shot))
                return
            if clicks == 0:
                res.status = "launcher_not_found" if res.vendors else "no_chat_detected"
                res.failure_reason = ("chat vendor detected but no visible launcher" if res.vendors else None)
                return
            shot2 = out_dir / f"chat_{tag}_2_opened.png"
            await page.screenshot(path=str(shot2))
            res.screenshots.append(str(shot2))

            after_text = await self._frames_text(page)
            new_lines = []
            for k, t in after_text.items():
                for l in t.split("\n"):
                    l = l.strip()
                    if l and (l not in before_lines or k not in before_frames) and l not in new_lines:
                        new_lines.append(l)
            res.widget_text = "\n".join(new_lines)[:6000]
            res.visible_options = sorted((await self._buttons(page)) - before_buttons)[:30]
            res.prechat_form = (await self._inputs_visible(page)) > 0
            vendors_after = detect_vendors(" ".join(req_urls) + " " + " ".join(f.url for f in page.frames))
            for v, sig in vendors_after.items():
                res.vendors.setdefault(v, sig)
            res.provider = _pick_provider(res.vendors)
            if res.status == "auth_required":
                pass
            elif AUTH_WALL.search(res.widget_text):
                res.status = "auth_required"
                res.failure_reason = "chat requires signing in to a customer account (not attempted)"
            elif CHAT_CONTENT_RE.search(res.widget_text) or any(CHAT_CONTENT_RE.search(o) for o in res.visible_options)                     or len(page.frames) > len(before_frames):
                res.status = "opened"
            else:
                res.failure_reason = "launcher clicked but no widget content became visible"
            _analyze_widget_text(res)
            if res.prechat_form:
                res.steps.append({"action": "observe", "note": "pre-chat form with input fields shown; not filled"})
        finally:
            res.proxied_requests = proxied["n"]
            if hybrid:
                res.credits, res.credits_estimated = proxied["doc_credits"], False
            else:  # proxy-port mode returns no credit header: estimate per proxied request
                res.credits, res.credits_estimated = proxied["n"] * (10 if residential else 1), True
            await ctx.close()


def clicks_to_human(page_depth: int | None, widget_clicks: int | None) -> int | None:
    """Clicks from the homepage to *select* the human option: navigation + widget clicks + 1."""
    if page_depth is None or widget_clicks is None:
        return None
    return page_depth + widget_clicks + 1
