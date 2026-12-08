"use client";

import Link from "next/link";
import { Fragment, useEffect, useMemo, useState } from "react";
import { API, LOAD_ERROR, PUBLIC_MODE, get, type Batch, type MasterRow, type Progress, type StatusCounts } from "@/lib/api";
import { Card, Pill, Stat, type Tone } from "@/components/ui";

// Research status -> [label, bar colour, pill tone]. Status colours are reserved for state, and every
// segment is also named in the legend and the tables (never colour alone).
const STATUS: Record<keyof StatusCounts, [string, string, Tone]> = {
  completed: ["Completed", "#0ca30c", "good"],
  partial: ["Partial", "#e8a200", "warn"],
  blocked: ["Blocked", "#e05a00", "bad"],
  failed: ["Failed", "#d03030", "bad"],
  in_progress: ["In progress", "#257de0", "info"],
  interrupted: ["Interrupted (resumable)", "#7aa7e0", "info"],
  pending: ["Not researched (skipped)", "#e2e8f0", "muted"],
};
const ORDER = Object.keys(STATUS) as (keyof StatusCounts)[];
const HELP: Record<string, string> = {
  completed: "All required steps finished: page crawl, chat stage, summary and a v2 score",
  partial: "Finished, but a required step is incomplete (e.g. chat attempt failed)",
  blocked: "Finished, but CAPTCHA / robots.txt / sign-in prevented a step (never bypassed)",
  failed: "Job failed (e.g. homepage unreachable); not retried automatically",
  in_progress: "Queued or running now",
  interrupted: "Stopped before finishing (memory guard, repeated failures, process stopped); resumable",
  pending: "In the master list but not crawled. In the final dataset these brands were skipped because their official website failed the pre-crawl validity check.",
};

function StackBar({ c, total, height = "h-3" }: { c: StatusCounts; total: number; height?: string }) {
  return (
    <div className={`flex ${height} w-full gap-[2px] overflow-hidden rounded-full bg-white`}>
      {ORDER.filter((k) => c[k] > 0).map((k) => (
        <div key={k} title={`${STATUS[k][0]}: ${c[k]}`} className="h-full first:rounded-l-full last:rounded-r-full"
          style={{ width: `${(100 * c[k]) / total}%`, background: STATUS[k][1], minWidth: 3 }} />
      ))}
    </div>
  );
}

function Legend() {
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-600">
      {ORDER.map((k) => (
        <span key={k} className="inline-flex items-center gap-1.5" title={HELP[k]}>
          <span className="inline-block h-2.5 w-2.5 rounded-sm ring-1 ring-inset ring-slate-300" style={{ background: STATUS[k][1] }} />
          {STATUS[k][0]}
        </span>
      ))}
    </div>
  );
}

const statusPill = (s: string) => {
  const v = STATUS[s as keyof StatusCounts];
  return <Pill tone={v ? v[2] : "muted"} title={HELP[s]}>{v ? v[0] : s}</Pill>;
};

function BatchRow({ b }: { b: Batch }) {
  const [open, setOpen] = useState(false);
  const [detail, setDetail] = useState<Batch | null>(null);
  useEffect(() => { if (open && !detail) get<Batch>(`/api/batches/${b.batch_id}`).then(setDetail).catch(() => {}); }, [open, detail, b.batch_id]);
  return (
    <Fragment>
      <tr className="hover:bg-slate-50">
        <td className="px-3 py-2">
          <button onClick={() => setOpen(!open)} className="text-left text-sky-700 hover:underline">
            {open ? "▾" : "▸"} {b.label}
          </button>
          <div className="font-mono text-[11px] text-slate-400">{b.batch_id}</div>
        </td>
        <td className="px-3 py-2">
          {b.status === "incomplete" ? <Pill tone="warn" title={`${b.resumable_jobs} job(s) can be resumed`}>Incomplete · {b.resumable_jobs} resumable</Pill>
            : b.status === "stopped" ? <Pill tone="warn" title={b.stop_reason ?? ""}>Stopped</Pill>
            : <Pill tone="good">Complete</Pill>}
        </td>
        <td className="px-3 py-2 tabular-nums">{b.brands}</td>
        <td className="w-56 px-3 py-2"><StackBar c={b.counts} total={b.brands || 1} height="h-2" />
          <div className="mt-1 text-[11px] text-slate-500">
            {ORDER.filter((k) => b.counts[k]).map((k) => `${b.counts[k]} ${STATUS[k][0].toLowerCase()}`).join(" · ")}
          </div>
        </td>
        <td className="px-3 py-2 tabular-nums">{b.credits_used}</td>
        <td className="px-3 py-2 tabular-nums">{b.credits_per_brand ?? "–"}</td>
        <td className="px-3 py-2 text-xs text-slate-500">{b.started_at ? new Date(b.started_at).toLocaleString() : "–"}</td>
        <td className="px-3 py-2 text-xs"><a className="text-sky-700 hover:underline" href={`${API}/api/brands/export?batch=${b.batch_id}`}>CSV</a></td>
      </tr>
      {open && (
        <tr className="bg-slate-50/60">
          <td colSpan={8} className="px-6 py-3">
            {b.status === "incomplete" && (
              <div className="mb-3 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
                Resume this batch (finished brands are skipped; interrupted brands reuse saved pages and chat attempts):
                <code className="ml-2 rounded bg-white px-1.5 py-0.5 font-mono">python -m scripts.run_research_batch --resume {b.batch_id}</code>
              </div>
            )}
            {b.stop_reason && <div className="mb-2 text-xs text-slate-600">Stop reason: {b.stop_reason}</div>}
            {!detail ? <div className="text-xs text-slate-500">Loading…</div> : (
              <table className="w-full text-left text-xs">
                <thead className="text-slate-500"><tr>{["Brand", "Industry", "Research status", "Crawl", "Pages", "Credits", "Resume action", "Note"].map((h) => <th key={h} className="py-1 pr-3 font-medium">{h}</th>)}</tr></thead>
                <tbody className="divide-y divide-slate-100">
                  {detail.jobs?.map((j) => (
                    <tr key={j.job_id}>
                      <td className="py-1 pr-3"><Link className="text-sky-700 hover:underline" href={`/brands/${j.brand_id}`}>{j.brand}</Link></td>
                      <td className="py-1 pr-3 text-slate-600">{j.industry_group}</td>
                      <td className="py-1 pr-3">{statusPill(j.research_status)}</td>
                      <td className="py-1 pr-3">{j.crawl_status}</td>
                      <td className="py-1 pr-3 tabular-nums">{j.pages_crawled}</td>
                      <td className="py-1 pr-3 tabular-nums">{j.credits_used}</td>
                      <td className="py-1 pr-3">{j.resume_action === "skip" ? "none (finished)" : j.resume_action}</td>
                      <td className="max-w-xs truncate py-1 pr-3 text-slate-500" title={j.failure_reason ?? ""}>{j.failure_reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </td>
        </tr>
      )}
    </Fragment>
  );
}

export default function ProgressPage() {
  const [p, setP] = useState<Progress | null>(null);
  const [rows, setRows] = useState<MasterRow[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [status, setStatus] = useState("all");
  const [industry, setIndustry] = useState("all");
  const [q, setQ] = useState("");
  const [limit, setLimit] = useState(50);

  useEffect(() => {
    Promise.all([get<Progress>("/api/progress"), get<MasterRow[]>("/api/master")])
      .then(([a, b]) => { setP(a); setRows(b); })
      .catch(() => setErr(LOAD_ERROR));
  }, []);

  const filtered = useMemo(() => (rows ?? []).filter((r) =>
    (status === "all" || r.research_status === status) && (industry === "all" || r.industry_group === industry) &&
    (!q || r.name.toLowerCase().includes(q.toLowerCase()))), [rows, status, industry, q]);
  const counts = p ? (Object.fromEntries(ORDER.map((k) => [k, p[k]])) as StatusCounts) : null;

  return (
    <main className="mx-auto w-full max-w-[96rem] space-y-6 px-6 py-8">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Research progress · HumanReach 500</h1>
          <p className="mt-1 text-sm text-slate-500">
            The initial 10-brand study was expanded to a 500-brand master list, researched in batches on 7–8 December 2026.
            A brand counts as completed only when every required research step finished.{" "}
            <Link href="/about" className="text-sky-700 hover:underline">Methodology and status definitions</Link>
          </p>
        </div>
        <div className="flex flex-wrap gap-2 text-sm">
          {(PUBLIC_MODE ? [["Results (500 brands)", "scope=master"]] : [["Master list (500)", "scope=master"], ["Completed brands", "scope=completed"], ["All researched", "scope=researched"]]).map(([t, qs]) => (
            <a key={qs} href={`${API}/api/brands/export?${qs}`}
              className="rounded-lg border border-slate-300 bg-white px-3 py-2 font-medium text-slate-700 hover:bg-slate-50">CSV: {t}</a>
          ))}
        </div>
      </div>

      {err && <div className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">{err}</div>}

      <div className={`grid grid-cols-2 gap-3 md:grid-cols-4 ${PUBLIC_MODE ? "lg:grid-cols-8" : "lg:grid-cols-10"}`}>
        <Stat label="Target" value={p?.target_brands ?? "–"} sub={p ? `${p.master_list_brands} in master list` : undefined} />
        <Stat label="Completed" value={p?.completed ?? "–"} sub={p ? `${p.completion_pct}% of 500` : undefined} />
        <Stat label="Skipped" value={p?.pending ?? "–"} sub="website unreachable" />
        <Stat label="In progress" value={p ? p.in_progress : "–"} sub={p?.interrupted ? `+${p.interrupted} interrupted` : "running now"} />
        <Stat label="Partial" value={p?.partial ?? "–"} />
        <Stat label="Blocked" value={p?.blocked ?? "–"} sub="CAPTCHA / robots / sign-in" />
        <Stat label="Failed" value={p?.failed ?? "–"} />
        <Stat label="Researched" value={p ? `${p.researched_pct}%` : "–"} sub={p ? `${p.researched} brands with results` : undefined} />
        {!PUBLIC_MODE && <Stat label="Credits used" value={p?.credits_used_total ?? "–"} sub="all batches" />}
        {!PUBLIC_MODE && <Stat label="Avg credits" value={p?.avg_credits_per_completed_brand ?? "–"} sub="per completed brand" />}
      </div>

      {p && !PUBLIC_MODE && p.budget && p.credits_by_status && p.credits_by_type && p.phase2_credits !== undefined && (
        <Card title="Credits" right={<span className="text-xs text-slate-500">project requests only · shared ScrapeOps account not attributed</span>}>
          <div className="grid gap-4 text-sm md:grid-cols-3">
            <div>
              <div className="text-xs uppercase tracking-wide text-slate-500">Budgets (.env)</div>
              <div className="mt-1 text-slate-700">{p.budget.per_brand} per brand · {p.budget.per_batch} per batch</div>
              <div className="text-slate-700">Total budget: <span className="font-semibold tabular-nums">{p.phase2_credits}</span> of {p.budget.phase2_total} used</div>
              <div className="mt-2 h-2 rounded-full bg-slate-100"><div className="h-2 rounded-full bg-slate-500" style={{ width: `${Math.min(100, (100 * p.phase2_credits) / p.budget.phase2_total)}%` }} /></div>
              <div className="mt-2 text-slate-500">Avg {p.avg_credits_per_researched_brand ?? "–"} per researched brand</div>
            </div>
            <div>
              <div className="text-xs uppercase tracking-wide text-slate-500">By brand status</div>
              <table className="mt-1 w-full"><tbody>
                {Object.entries(p.credits_by_status).map(([k, v]) => (
                  <tr key={k} className="border-t border-slate-100"><td className="py-0.5 text-slate-600">{k}</td><td className="py-0.5 text-right tabular-nums text-slate-800">{v}</td></tr>))}
              </tbody></table>
            </div>
            <div>
              <div className="text-xs uppercase tracking-wide text-slate-500">By request type (batch 2 onward)</div>
              <table className="mt-1 w-full"><tbody>
                {Object.keys(p.credits_by_type).length === 0 && <tr><td className="py-0.5 text-slate-400">no breakdown yet</td></tr>}
                {Object.entries(p.credits_by_type).map(([k, v]) => (
                  <tr key={k} className="border-t border-slate-100"><td className="py-0.5 font-mono text-xs text-slate-600">{k}</td><td className="py-0.5 text-right tabular-nums text-slate-800">{v}</td></tr>))}
              </tbody></table>
            </div>
          </div>
        </Card>
      )}

      <Card title="Overall completion" right={<span className="text-xs text-slate-500">{p ? `${p.completion_pct}% completed · ${p.researched_pct}% researched` : ""}</span>}>
        {counts && <div className="space-y-3"><StackBar c={counts} total={p!.target_brands} height="h-5" /><Legend /></div>}
      </Card>

      <div className="grid gap-6 xl:grid-cols-5">
        <Card title="Progress by industry" className={PUBLIC_MODE ? "xl:col-span-5" : "xl:col-span-2"}>
          <table className="w-full text-left text-sm">
            <thead className="text-xs uppercase tracking-wide text-slate-500">
              <tr><th className="py-1 pr-2 font-medium">Industry</th><th className="py-1 pr-2 font-medium">Done</th><th className="w-40 py-1 font-medium">Status</th></tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {p?.industries.map((i) => (
                <tr key={i.industry_group} className="cursor-pointer hover:bg-slate-50" onClick={() => { setIndustry(i.industry_group); setLimit(50); }}>
                  <td className="py-1.5 pr-2 text-slate-700">{i.industry_group}</td>
                  <td className="py-1.5 pr-2 text-xs tabular-nums text-slate-600" title={`${i.researched} researched`}>{i.completed}/{i.total}</td>
                  <td className="py-1.5"><StackBar c={i} total={i.total} height="h-2" /></td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="mt-2 text-xs text-slate-500">Click an industry to filter the master list.</p>
        </Card>

        {!PUBLIC_MODE && <Card title="Batch history" className="xl:col-span-3"
          right={p?.incomplete_batches?.length ? <Pill tone="warn">{p.incomplete_batches.length} incomplete</Pill> : <Pill tone="good">No incomplete batches</Pill>}>
          <div className="-mx-5 overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-200 text-xs uppercase tracking-wide text-slate-500">
                <tr>{["Batch", "Status", "Brands", "Results", "Credits", "Per brand", "Started", ""].map((h) => <th key={h} className="px-3 py-2 font-medium">{h}</th>)}</tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {p?.batches?.slice().reverse().map((b) => <BatchRow key={b.batch_id} b={b} />)}
              </tbody>
            </table>
          </div>
          <p className="mt-3 text-xs text-slate-500">
            Research is complete; already-researched brands are never re-crawled automatically.
          </p>
        </Card>}
      </div>

      <Card title={`Master list · ${filtered.length} of ${rows?.length ?? 0}`}
        right={
          <div className="flex flex-wrap gap-2">
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search brand" aria-label="Search brand" className="w-40 rounded-md border border-slate-300 px-2 py-1 text-sm" />
            <select aria-label="Industry" value={industry} onChange={(e) => setIndustry(e.target.value)} className="rounded-md border border-slate-300 px-2 py-1 text-sm">
              <option value="all">All industries</option>
              {p?.industries.map((i) => <option key={i.industry_group}>{i.industry_group}</option>)}
            </select>
            <select aria-label="Research status" value={status} onChange={(e) => setStatus(e.target.value)} className="rounded-md border border-slate-300 px-2 py-1 text-sm">
              <option value="all">All statuses</option>
              {ORDER.map((k) => <option key={k} value={k}>{STATUS[k][0]}</option>)}
            </select>
          </div>
        }>
        <div className="-mx-5 overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 text-xs uppercase tracking-wide text-slate-500">
              <tr>{["#", "Brand", "Industry", "Website", "Research status", "Score", ...(PUBLIC_MODE ? [] : ["Credits", "Batch"])].map((h) => <th key={h} className="px-3 py-2 font-medium">{h}</th>)}</tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {filtered.slice(0, limit).map((r) => (
                <tr key={r.id} className="hover:bg-slate-50">
                  <td className="px-3 py-1.5 tabular-nums text-slate-500">{r.master_rank}</td>
                  <td className="px-3 py-1.5">
                    {r.research_status !== "pending" ? <Link className="text-sky-700 hover:underline" href={`/brands/${r.id}`}>{r.name}</Link> : r.name}
                    {r.phase === 1 && <span className="ml-2 text-[11px] text-slate-500">initial study</span>}
                    <div className="font-mono text-[11px] text-slate-500">{r.brand_key}</div>
                  </td>
                  <td className="px-3 py-1.5 text-slate-600">{r.industry_group}</td>
                  <td className="px-3 py-1.5 text-xs"><a className="text-slate-600 hover:underline" href={r.homepage_url} target="_blank" rel="noreferrer">{r.homepage_url.replace(/^https:\/\//, "")}</a>
                    {r.website_check && <div className={`text-[11px] ${r.website_check.startsWith("ok") ? "text-slate-400" : "text-rose-600"}`}>{r.website_check}</div>}</td>
                  <td className="px-3 py-1.5">{statusPill(r.research_status)}</td>
                  <td className="px-3 py-1.5 tabular-nums">{r.score ?? <span className="text-slate-400">–</span>}{r.score !== null && r.provisional ? <span className="text-amber-700">*</span> : ""}</td>
                  {!PUBLIC_MODE && <td className="px-3 py-1.5 tabular-nums">{r.credits_used ?? "–"}</td>}
                  {!PUBLIC_MODE && <td className="px-3 py-1.5 font-mono text-[11px] text-slate-500">{r.batch_id ?? ""}</td>}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {filtered.length > limit && (
          <button onClick={() => setLimit(limit + 100)} className="mt-3 text-sm text-sky-700 hover:underline">Show 100 more</button>
        )}
        <p className="mt-2 text-xs text-slate-500">* provisional score (some components could not be assessed from public evidence).</p>
      </Card>
    </main>
  );
}
