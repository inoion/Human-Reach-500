"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { API, EXCLUDED_FROM_AVERAGES, LOAD_ERROR, PUBLIC_MODE, get, scorePct, type Brand, type Job, type Stats } from "@/lib/api";
import { Card, Pill, Stat, Unknown, label } from "@/components/ui";
import { AI_STATUS, CHAT_BUCKET, HumanPill, Limits, PHONE_CLASS, PhoneClassPill, ResearchStatusPill, chatBucket, phoneBucket, supportPhone } from "@/lib/research";


function ScoreCell({ job }: { job: Job | null }) {
  const s = job?.score;
  const pct = scorePct(s);
  if (!s || s.total === null) return <Unknown />;
  const of = 100 - s.breakdown.unscored_points;
  return (
    <div className="flex items-center gap-2">
      <span className="w-8 text-right font-semibold tabular-nums" title={`${s.total} of ${of} assessable points`}>{Math.round(s.total)}</span>
      <div className="h-1.5 w-20 rounded-full bg-slate-100" role="img" aria-label={`${pct ?? 0}% of assessable points`}>
        <div className="h-1.5 rounded-full bg-[#257de0]" style={{ width: `${pct ?? 0}%` }} title={`${s.total} of ${of} assessable points (${pct}%)`} />
      </div>
      {s.provisional && (
        <Pill tone="warn" title={`Provisional: ${s.breakdown.unscored_points} pts could not be assessed. ${s.missing_evidence.join("; ")}`}>
          provisional · of {100 - s.breakdown.unscored_points}
        </Pill>
      )}
    </div>
  );
}

function Phone({ j }: { j: Job | null }) {
  if (!j || (j.phone_visible === null && !j.phone_number)) return <Unknown />;
  if (!j.phone_number) return <span className="text-xs text-slate-500" title="No customer-support number on the inspected support/contact pages">None found in inspected pages</span>;
  const counts = supportPhone(j);
  return (
    <div className="space-y-0.5">
      <div className={`font-mono text-xs ${counts ? "" : "text-slate-400 line-through"}`}
        title={counts ? "" : "Recorded as evidence; not counted as customer-support access"}>{j.phone_number}</div>
      <PhoneClassPill j={j} />
      {counts && <div className="text-xs text-slate-500">
        {j.phone_visible ? "visible" : "link only"} · {j.phone_clicks ?? "?"} click{j.phone_clicks === 1 ? "" : "s"}
      </div>}
    </div>
  );
}

function ChatCell({ j }: { j: Job | null }) {
  if (!j) return <Unknown />;
  const b = chatBucket(j);
  const ai = j.ai_assistant_status ? AI_STATUS[j.ai_assistant_status] : null;
  return (
    <div className="space-y-0.5 text-xs">
      <div>{b === "none_found" ? <span className="text-slate-500">None found</span> : b === "not_verified" ? <Unknown /> :
        <>{j.chat_provider ?? "Vendor not identified"} · <span className="text-slate-500">{CHAT_BUCKET[b].toLowerCase()}</span></>}</div>
      {ai && j.ai_assistant_status !== "not_verified" && j.ai_assistant_status !== "not_observed" &&
        <Pill tone={ai[1]} title={j.ai_disclosure_text ?? ""}>{ai[0]}{j.ai_assistant_name ? `: ${j.ai_assistant_name}` : ""}</Pill>}
    </div>
  );
}

export default function Dashboard() {
  const [brands, setBrands] = useState<Brand[] | null>(null);
  const [stats, setStats] = useState<Stats | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [industry, setIndustry] = useState("all");
  const [scoreBand, setScoreBand] = useState("all");
  const [phoneF, setPhoneF] = useState("all");
  const [chatF, setChatF] = useState("all");
  const [study, setStudy] = useState("all");

  const load = useCallback(async () => {
    try {
      const [b, s] = await Promise.all([get<Brand[]>("/api/brands"), get<Stats>("/api/dashboard/stats")]);
      setBrands(b); setStats(s); setError(null);
    } catch {
      setError(LOAD_ERROR);
    }
  }, []);

  useEffect(() => { const t = setTimeout(load, 0); return () => clearTimeout(t); }, [load]);
  useEffect(() => {
    if (!stats?.crawl_running) return;
    const t = setInterval(load, 10000);
    return () => clearInterval(t);
  }, [stats?.crawl_running, load]);

  const ind = (b: Brand) => b.industry_group ?? b.industry ?? "Unknown";
  const industries = useMemo(() => [...new Set((brands ?? []).map(ind))].sort(), [brands]);
  const rows = useMemo(() => (brands ?? []).filter((b) =>
    (!q || b.name.toLowerCase().includes(q.toLowerCase()) || (b.latest?.chat_provider ?? "").toLowerCase().includes(q.toLowerCase())) &&
    (industry === "all" || ind(b) === industry) &&
    (study === "all" || String(b.phase) === study) &&
    (scoreBand === "all" || inBand(b.latest, scoreBand)) &&
    (phoneF === "all" || phoneBucket(b.latest) === phoneF) &&
    (chatF === "all" || chatBucket(b.latest) === chatF)
  ).sort((a, b) => sortKey(b) - sortKey(a) || a.name.localeCompare(b.name)), [brands, q, industry, scoreBand, phoneF, chatF, study]);

  const crawled = stats && stats.crawled_brands > 0;

  return (
    <main className="mx-auto w-full max-w-[96rem] space-y-6 px-6 py-8">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Human reachability of customer support</h1>
          <p className="mt-1 text-sm text-slate-500">
            {stats?.total_brands ?? "–"} researched US brands of a 500-brand master list (an initial 10-brand study,
            then expanded to 500, <Link href="/progress" className="text-sky-700 hover:underline">see progress</Link>) · an observational study of publicly accessible support paths
            (no sign-in, no messages sent), collected 7–8 December 2026. It does not measure agent response times or service quality,
            and the companies listed did not participate in or endorse it.{" "}
            <Link href="/about" className="text-sky-700 hover:underline">Methodology, scoring and limitations</Link>
          </p>
        </div>
        <div className="flex gap-2">
          <a href={`${API}/api/brands/export`}
            className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50">
            {PUBLIC_MODE ? "Download CSV (500 brands)" : "Export CSV"}
          </a>
          <Link href="/progress"
            className="rounded-lg bg-slate-900 px-3 py-2 text-sm font-medium text-white hover:bg-slate-700">
            Research progress
          </Link>
        </div>
      </div>

      {error && <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</div>}

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 lg:grid-cols-7">
        <Stat label="Brands" value={stats?.total_brands ?? "–"} sub={stats ? `${stats.successful_brands} crawled` : undefined} />
        <Stat label="Avg % of assessable points" value={stats?.average_score_pct != null ? `${stats.average_score_pct}%` : "–"}
          sub={stats ? `${stats.average_basis.brands_included} brands (${stats.average_basis.provisional_included} provisional) · blocked and failed excluded` : undefined} />
        <Stat label="Support phone" value={stats ? stats.brands_with_general_phone : "–"}
          sub={stats ? `general · +${stats.brands_with_department_phone_only} department-only` : undefined} />
        <Stat label="Live chat" value={stats?.brands_with_live_chat ?? "–"} sub="widget detected" />
        <Stat label="AI assistant" value={stats?.brands_with_ai_assistant ?? "–"} sub="identified in chat" />
        <Stat label="Human option in chat" value={stats?.brands_with_verified_human_option ?? "–"}
          sub={stats ? `shown in widget · ${stats.brands_with_stated_human_option} stated on page` : undefined} />
        <Stat label="Brands with access limits" value={stats?.brands_with_access_limit ?? "–"}
          sub={stats ? `each brand counted once · ${stats.brands_with_captcha} CAPTCHA · ${stats.brands_with_robots_limit} robots · ${stats.brands_with_sign_in_limit} sign-in (a brand can have several)` : undefined} />
      </div>

      {!crawled && stats && (
        <Card><p className="text-sm text-slate-600">No results are available.</p></Card>
      )}

      {crawled && (
        <div className="grid gap-6 lg:grid-cols-3">
          <Card title="Average % of assessable points, by industry" className="lg:col-span-2">
            <div className="h-64">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={stats.industry_scores} margin={{ top: 8, right: 8, left: -12, bottom: 8 }}>
                  <CartesianGrid vertical={false} stroke="#e7e7e7" />
                  <XAxis dataKey="industry" tick={{ fontSize: 10, fill: "#666666" }} axisLine={{ stroke: "#c2c2c2" }} tickLine={false} interval={0} angle={-20} textAnchor="end" height={50} />
                  <YAxis domain={[0, 100]} tick={{ fontSize: 11, fill: "#666666" }} axisLine={false} tickLine={false} />
                  <Tooltip cursor={{ fill: "#f1f5f9" }}
                    formatter={(v) => [`${v}%`, "Average % of assessable points"]}
                    labelFormatter={(l, p) => `${l} · ${p?.[0]?.payload?.brands ?? 0} brand(s), ${p?.[0]?.payload?.provisional ?? 0} provisional`} />
                  <Bar dataKey="average_score_pct" fill="#257de0" radius={[4, 4, 0, 0]} maxBarSize={40} />
                </BarChart>
              </ResponsiveContainer>
            </div>
            <p className="mt-2 text-xs text-slate-500">
              Each brand&apos;s score is converted to a percentage of the points that could be assessed for it (points earned ÷ assessable
              points × 100), then averaged. Completed and partial brands with an assessable score are included; partial brands&apos;
              scores are provisional. Blocked and failed brands are excluded. This measures how reachable support was in the
              inspected public pages, not customer-service quality, and it is not a ranking. Research metric, not a legal compliance determination.
            </p>
          </Card>
          <Card title="Collection">
            <dl className="space-y-2 text-sm">
              <Row k="Pages collected" v={stats.pages_collected} />
              {!PUBLIC_MODE && stats.credits_used_all_time !== undefined &&
                <Row k="ScrapeOps credits (all crawls)" v={stats.credits_used_all_time.toLocaleString()} />}
              <Row k="Provisional scores" v={`${stats.provisional_scores} of ${stats.crawled_brands}`} />
              <Row k="In averages" v={`${stats.average_basis.brands_included} brands`} />
              <Row k="Excluded from averages" v={`${stats.average_basis.excluded.blocked} blocked · ${stats.average_basis.excluded.failed} failed · ${stats.average_basis.excluded.no_assessable_score} unassessable`} />
            </dl>
            {!PUBLIC_MODE && <Link href="/crawls" className="mt-4 inline-block text-sm font-medium text-sky-700 hover:underline">Crawl history →</Link>}
          </Card>
        </div>
      )}

      <Card title="Brand results"
        right={
          <div className="flex flex-wrap gap-2">
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search brand or vendor" aria-label="Search brand or chat vendor"
              className="w-48 rounded-md border border-slate-300 px-2 py-1 text-sm" />
            <select aria-label="Industry" value={industry} onChange={(e) => setIndustry(e.target.value)} className="rounded-md border border-slate-300 px-2 py-1 text-sm">
              <option value="all">All industries</option>
              {industries.map((i) => <option key={i}>{i}</option>)}
            </select>
            <select aria-label="Study group" value={study} onChange={(e) => setStudy(e.target.value)} className="rounded-md border border-slate-300 px-2 py-1 text-sm">
              <option value="all">All brands</option>
              <option value="1">Initial 10-brand study</option>
              <option value="2">500-brand expansion</option>
            </select>
            <select aria-label="Score band" value={scoreBand} onChange={(e) => setScoreBand(e.target.value)} className="rounded-md border border-slate-300 px-2 py-1 text-sm">
              <option value="all">All scores</option>
              <option value="60">60–100% of assessable</option><option value="30">30–59%</option><option value="0">0–29%</option>
              <option value="prov">Provisional only</option><option value="final">Fully assessed only</option>
            </select>
            <select aria-label="Phone result" value={phoneF} onChange={(e) => setPhoneF(e.target.value)} className="rounded-md border border-slate-300 px-2 py-1 text-sm">
              <option value="all">All phone results</option>
              {Object.entries(PHONE_CLASS).map(([k, [t]]) => <option key={k} value={k}>{t}</option>)}
              <option value="none_found">None found</option>
            </select>
            <select aria-label="Chat result" value={chatF} onChange={(e) => setChatF(e.target.value)} className="rounded-md border border-slate-300 px-2 py-1 text-sm">
              <option value="all">All chat results</option>
              {Object.entries(CHAT_BUCKET).map(([k, t]) => <option key={k} value={k}>{t}</option>)}
            </select>
          </div>
        }>
        <div className="-mx-5 overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 text-xs uppercase tracking-wide text-slate-500">
              <tr>
                {["Brand", "Industry", "Score (points)", "Phone", "Chat / AI", "Human option", "Access limits", "Research status"].map((h) =>
                  <th key={h} className="px-3 py-2 font-medium">{h}</th>)}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {rows.map((b) => {
                const j = b.latest;
                return (
                  <tr key={b.id} className="hover:bg-slate-50">
                    <td className="px-3 py-3 font-medium"><Link href={`/brands/${b.id}`} className="text-sky-700 hover:underline">{b.name}</Link></td>
                    <td className="px-3 py-3 text-slate-600">{ind(b)}{b.phase === 1 && <div className="text-[11px] text-slate-500">initial study</div>}</td>
                    <td className="px-3 py-3"><ScoreCell job={j} /></td>
                    <td className="px-3 py-3"><Phone j={j} /></td>
                    <td className="px-3 py-3"><ChatCell j={j} /></td>
                    <td className="px-3 py-3"><HumanPill j={j} /></td>
                    <td className="px-3 py-3"><Limits j={j} /></td>
                    <td className="px-3 py-3">
                      {b.in_progress ? <Pill tone="warn">running</Pill>
                        : <ResearchStatusPill s={b.research_status} />}
                      {j && <div className="mt-1 text-xs text-slate-500">chat: {label(j.interaction_status)}</div>}
                    </td>
                  </tr>
                );
              })}
              {brands && rows.length === 0 && <tr><td colSpan={8} className="px-5 py-6 text-center text-slate-500">No brands match the filters.</td></tr>}
            </tbody>
          </table>
        </div>
        <p className="mt-3 text-xs text-slate-500">
          <b>Not verified</b> means the evidence could not establish the value (missing evidence). It is not a negative finding.
          <b> None found</b> / <b>Not found in inspected content</b> describe only what was inspected. A chat widget&apos;s first screen
          without a human option does not show that human support is unavailable, and an AI assistant is not a verified human.
          Struck-through numbers are recorded as evidence but are not customer-support lines. <b>Blocked</b> and <b>failed</b> brands could not be fully inspected; their results are not evidence that support is missing.
          Scores show points earned; the bar shows them as a percentage of the brand&apos;s assessable points. Rows are ordered by that percentage
          with blocked, failed and unscored brands last. The order is for browsing and is not a ranking of customer-service quality.
        </p>
      </Card>
    </main>
  );
}

function Row({ k, v }: { k: string; v: React.ReactNode }) {
  return <div className="flex justify-between gap-4"><dt className="text-slate-500">{k}</dt><dd className="font-medium tabular-nums">{v}</dd></div>;
}

function inBand(j: Job | null, band: string) {
  const s = j?.score;
  if (band === "prov") return !!s?.provisional;
  if (band === "final") return !!s && !s.provisional;
  const pct = scorePct(s);
  if (pct === null) return false;
  const lo = Number(band);
  return pct >= lo && pct < (lo === 60 ? 101 : lo === 30 ? 60 : 30);
}

/** Default order: % of assessable points; blocked, failed and unscored brands last (never mixed into the order). */
function sortKey(b: Brand): number {
  const pct = scorePct(b.latest?.score);
  if (EXCLUDED_FROM_AVERAGES.has(b.research_status ?? "") || pct === null) return -1;
  return pct;
}

