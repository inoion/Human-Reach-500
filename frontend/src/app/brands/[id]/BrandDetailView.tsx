"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { PUBLIC_MODE, evidenceUrl, get, scorePct, type BrandDetail, type ScoreComponent } from "@/lib/api";
import { Card, Pill, Unknown, label, statusTone } from "@/components/ui";
import { AI_STATUS, HUMAN_STATUS, HumanPill, LIMIT_LABEL, PhoneClassPill, ResearchStatusPill, supportPhone } from "@/lib/research";

const COMPONENTS: [key: "phone" | "human" | "chat" | "disclosure", name: string][] = [
  ["phone", "Phone accessibility"], ["human", "Human-support option"], ["chat", "Live chat accessibility"],
  ["disclosure", "Support-channel disclosure"],
];

function ComponentBar({ name, c }: { name: string; c: ScoreComponent }) {
  return (
    <div>
      <div className="flex justify-between text-sm">
        <span className="font-medium text-slate-700">{name}</span>
        <span className="tabular-nums text-slate-700">
          {c.points === null ? <Unknown /> : <>{c.points}<span className="text-slate-400"> / {c.max}</span></>}
        </span>
      </div>
      <div className="mt-1 h-2 rounded-full bg-slate-100">
        {c.points !== null && <div className="h-2 rounded-full bg-[#257de0]" style={{ width: `${(c.points / c.max) * 100}%` }} />}
      </div>
      <div className="mt-1 flex items-center gap-2 text-xs text-slate-500">
        {!c.verified && <Pill tone="warn">unverified</Pill>}<span>{c.basis}</span>
      </div>
    </div>
  );
}

function Field({ k, children }: { k: string; children: React.ReactNode }) {
  return (
    <div className="grid grid-cols-3 gap-3 py-2 text-sm">
      <dt className="text-slate-500">{k}</dt><dd className="col-span-2 break-words">{children}</dd>
    </div>
  );
}

const yesNo = (v: boolean | null | undefined) => (v === null || v === undefined ? <Unknown /> : v ? "Yes" : "No");

export default function BrandDetailView({ id }: { id: string }) {
  const [d, setD] = useState<BrandDetail | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [evFilter, setEvFilter] = useState("all");
  useEffect(() => { get<BrandDetail>(`/api/brands/${id}`).then(setD).catch((e) => setErr(e.message)); }, [id]);

  if (err) return <main className="mx-auto max-w-6xl p-8 text-rose-700">{err}</main>;
  if (!d) return <main className="mx-auto max-w-6xl p-8 text-slate-500">Loading…</main>;
  const j = d.latest;
  const s = j?.score;
  const shots = j && !PUBLIC_MODE ? j.chat_interactions.filter((c) => !c.excluded_reason).flatMap((c) => (c.screenshots ?? []).map((p) => ({ p, c }))) : [];
  const shotCount = j ? j.chat_interactions.filter((c) => !c.excluded_reason).reduce((n, c) => n + (c.screenshot_count ?? c.screenshots?.length ?? 0), 0) : 0;
  const findings = j ? [...new Set(j.evidence.map((e) => e.finding))].sort() : [];

  return (
    <main className="mx-auto w-full max-w-6xl space-y-6 px-6 py-8">
      <div>
        <Link href="/" className="text-sm text-sky-700 hover:underline">← All brands</Link>
        <div className="mt-2 flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold text-slate-900">{d.name}</h1>
          <Pill>{d.industry}</Pill>
          <ResearchStatusPill s={d.research_status} />
        </div>
        <a href={d.homepage_url} target="_blank" rel="noreferrer" className="text-sm text-slate-500 hover:underline">{d.homepage_url}</a>
      </div>

      {!j ? <Card><p className="text-sm text-slate-600">This brand has not been crawled yet.</p></Card> : (
        <>
          <div className="grid gap-6 lg:grid-cols-3">
            <Card title="HumanReach score">
              <div className="flex items-baseline gap-2">
                <span className="text-4xl font-semibold tabular-nums">{s?.total ?? "–"}</span>
                <span className="text-slate-500">/ {s ? 100 - s.breakdown.unscored_points : 100}</span>
                {s?.provisional && <Pill tone="warn">provisional</Pill>}
              </div>
              {scorePct(s) !== null && <div className="mt-1 text-sm text-slate-600">{scorePct(s)}% of assessable points</div>}
              {s?.provisional && (
                <div className="mt-3 rounded-md bg-amber-50 p-3 text-xs text-amber-900">
                  <div className="font-medium">{s.breakdown.unscored_points > 0
                    ? `Provisional: ${s.breakdown.unscored_points} of 100 pts could not be assessed (score is out of ${100 - s.breakdown.unscored_points}).`
                    : "Provisional: all components were scored, but some on unverified evidence."} Missing evidence:</div>
                  <ul className="mt-1 list-disc pl-4">{s.missing_evidence.map((m) => <li key={m}>{m}</li>)}</ul>
                </div>
              )}
              <p className="mt-3 text-xs text-slate-500">Scoring {s?.version}. Research metric, not a legal compliance determination.</p>
              {j.score_versions.length > 1 && (
                <div className="mt-2 text-xs text-slate-500">Score history: {j.score_versions.map((v) =>
                  `${v.version} ${v.total ?? "–"}${v.provisional ? " (prov.)" : ""}`).join(" → ")}</div>)}
            </Card>
            <Card title="Score breakdown" className="lg:col-span-2">
              <div className="space-y-4">
                {s && COMPONENTS.map(([k, n]) => <ComponentBar key={k} name={n} c={s.breakdown[k]} />)}
              </div>
            </Card>
          </div>

          <Card title="Findings">
            <dl className="divide-y divide-slate-100">
              <Field k="Phone number">{j.phone_number ? <>
                  <span className={`font-mono ${supportPhone(j) ? "" : "text-slate-400 line-through"}`}>{j.phone_number}</span>{" "}<PhoneClassPill j={j} />
                  {j.phone_department && <div className="text-xs text-slate-600">{j.phone_department}</div>}
                  {!supportPhone(j) && <div className="text-xs text-slate-500">Kept as evidence; not counted as customer-support access.</div>}</>
                  : j.phone_visible === false ? "No customer-support number found on the inspected support/contact pages" : <Unknown />}</Field>
              <Field k="Clicks to support number">{supportPhone(j) ? <>{j.phone_clicks ?? <Unknown />} click(s) from homepage · {j.phone_visible ? "visible text" : "link / structured data only"}</> : <Unknown />}
                {j.phone_source_url && <div className="text-xs"><a className="text-sky-700 hover:underline" href={j.phone_source_url} target="_blank" rel="noreferrer">{j.phone_source_url}</a></div>}</Field>
              <Field k="Chat widget">{yesNo(j.chat_detected)}{j.chat_provider && <> · {j.chat_provider}</>} · {label(j.interaction_status)}{j.chat_clicks !== null && <> · opened at {j.chat_clicks} click(s)</>}</Field>
              <Field k="AI assistant">{j.ai_assistant_status ? <Pill tone={AI_STATUS[j.ai_assistant_status]?.[1] ?? "muted"}>{AI_STATUS[j.ai_assistant_status]?.[0] ?? j.ai_assistant_status}{j.ai_assistant_name ? `: ${j.ai_assistant_name}` : ""}</Pill> : <Unknown />}
                {j.ai_disclosure_text && j.ai_assistant_status === "observed_in_chat" && <div className="mt-1 text-xs text-slate-600">“{j.ai_disclosure_text}”</div>}
                <div className="text-xs text-slate-500">An AI assistant is not a verified human.</div></Field>
              <Field k="Human-support option"><HumanPill j={j} />
                {j.human_option_status && <div className="mt-1 text-xs text-slate-500">{HUMAN_STATUS[j.human_option_status]?.[2]}</div>}
                {j.human_option_text && <><div className="mt-1 text-xs text-slate-600">“{j.human_option_text}”</div>
                  <div className="text-xs text-slate-500">{j.human_option_clicks ?? "?"} click(s){j.human_option_verified ? " to select (final click counted, not performed)" : " (page depth)"}</div></>}
              </Field>
              <Field k="Support pages">{(j.support_page_urls ?? []).length ? j.support_page_urls!.map((u) => <div key={u} className="text-xs"><a className="text-sky-700 hover:underline" href={u} target="_blank" rel="noreferrer">{u}</a></div>) : <Unknown />}</Field>
              <Field k="Contact pages">{(j.contact_page_urls ?? []).length ? j.contact_page_urls!.map((u) => <div key={u} className="text-xs"><a className="text-sky-700 hover:underline" href={u} target="_blank" rel="noreferrer">{u}</a></div>) : <Unknown />}</Field>
              <Field k="Crawl">pages {label(j.page_crawl_status)} ({j.pages_crawled} OK) · chat {label(j.interaction_status)}
                {!PUBLIC_MODE && j.credits_used !== undefined && <> · {j.credits_used} credits</>}
                {!PUBLIC_MODE && (j.playwright_credits_estimated ?? 0) > 0 && <> + ~{j.playwright_credits_estimated} est. (proxy port)</>} · {j.finished_at ? new Date(j.finished_at).toLocaleDateString() : ""}</Field>
              {!PUBLIC_MODE && <Field k="robots.txt">{j.robots_note ?? <Unknown />}</Field>}
              {j.failure_reason && <Field k="Failure reason"><span className="text-rose-700">{j.failure_reason}</span></Field>}
            </dl>
          </Card>

          {((j.limitations ?? []).length > 0 || (j.review_notes ?? []).length > 0) && (
            <Card title="Limitations and review notes">
              {(j.limitations ?? []).length > 0 && (
                <ul className="space-y-1 text-sm">
                  {j.limitations!.map((l, i) => (
                    <li key={i} className="flex gap-2"><Pill tone={l.type === "captcha" ? "bad" : "warn"}>{LIMIT_LABEL[l.type] ?? l.type}</Pill>
                      <span className="text-xs text-slate-600">{l.detail}</span></li>))}
                </ul>)}
              {(j.review_notes ?? []).length > 0 && (
                <ul className="mt-3 list-disc space-y-1 pl-5 text-xs text-slate-700">
                  {j.review_notes!.map((n) => <li key={n}>{n}</li>)}
                </ul>)}
              <p className="mt-3 text-xs text-slate-500">CAPTCHAs, robots.txt rules and sign-in walls were respected, not bypassed. What they hide is reported as Not verified.</p>
            </Card>
          )}

          <Card title={`Chat interactions (${j.chat_interactions.length})`}>
            {j.chat_interactions.length === 0 ? <p className="text-sm text-slate-500">No interaction attempted.</p> : (
              <div className="space-y-4">
                {j.chat_interactions.map((c) => (
                  <div key={c.id} className={`rounded-lg border border-slate-200 p-4 ${c.excluded_reason ? "opacity-60" : ""}`}>
                    {c.excluded_reason && <div className="mb-2 text-xs font-medium text-amber-800">Excluded, not a chat attempt: {c.excluded_reason}</div>}
                    <div className="flex flex-wrap items-center gap-2 text-sm">
                      <Pill tone={statusTone(c.status)}>{label(c.status)}</Pill>
                      <Pill>{c.method}</Pill>
                      {c.provider && <Pill tone="info">{c.provider}</Pill>}
                      <a href={c.page_url} target="_blank" rel="noreferrer" className="truncate text-xs text-sky-700 hover:underline">{c.page_url}</a>
                    </div>
                    <div className="mt-2 grid gap-1 text-xs text-slate-600 md:grid-cols-2">
                      {!PUBLIC_MODE && <div>Launcher: {c.launcher ?? "—"}</div>}
                      <div>Clicks: page depth {c.page_depth ?? "?"} + widget {c.widget_clicks ?? 0}{c.clicks_to_human !== null && <> · to human: {c.clicks_to_human}</>}</div>
                      {c.human_option_text && <div className="md:col-span-2">Human option: “{c.human_option_text}”</div>}
                      {c.ai_disclosure_text && <div className="md:col-span-2">AI disclosure: “{c.ai_disclosure_text}”</div>}
                      {c.visible_options && c.visible_options.length > 0 && <div className="md:col-span-2">Visible options: {c.visible_options.join(" · ")}</div>}
                      {!PUBLIC_MODE && c.failure_reason && <div className="text-rose-700 md:col-span-2">Reason: {c.failure_reason}</div>}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </Card>

          <Card title={`Screenshots (${PUBLIC_MODE ? shotCount : shots.length})`}>
            {PUBLIC_MODE ? <p className="text-sm text-slate-500">{shotCount > 0
              ? `${shotCount} screenshot(s) of the chat widget were captured. Screenshots and captured pages are kept in the private research archive and are not published.`
              : "No screenshots captured."}</p> : shots.length === 0 ? <p className="text-sm text-slate-500">No screenshots captured.</p> : (
              <div className="grid gap-4 md:grid-cols-2">
                {shots.map(({ p, c }) => (
                  <figure key={p} className="overflow-hidden rounded-lg border border-slate-200">
                    <a href={evidenceUrl(p)} target="_blank" rel="noreferrer">
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img src={evidenceUrl(p)} alt={`${c.method} ${c.status} screenshot of ${c.page_url}`} className="w-full" />
                    </a>
                    <figcaption className="px-3 py-2 text-xs text-slate-500">{p.split("/").pop()} · {label(c.status)}</figcaption>
                  </figure>
                ))}
              </div>
            )}
          </Card>

          <Card title={`Evidence (${j.evidence.length})`} right={
            <select aria-label="Evidence finding" value={evFilter} onChange={(e) => setEvFilter(e.target.value)} className="rounded-md border border-slate-300 px-2 py-1 text-sm">
              <option value="all">All findings</option>
              {findings.map((f) => <option key={f}>{f}</option>)}
            </select>}>
            <div className="max-h-[32rem] space-y-2 overflow-y-auto">
              {j.evidence.filter((e) => evFilter === "all" || e.finding === evFilter).map((e, i) => (
                <div key={i} className="rounded-md border border-slate-100 bg-slate-50 p-2 text-xs">
                  <div className="flex flex-wrap items-center gap-2"><Pill>{label(e.finding)}</Pill>
                    <a href={e.source_url} target="_blank" rel="noreferrer" className="truncate text-sky-700 hover:underline">{e.source_url}</a>
                    {!PUBLIC_MODE && e.file_path && <a href={evidenceUrl(e.file_path)} target="_blank" rel="noreferrer" className="text-sky-700 hover:underline">file</a>}
                  </div>
                  {e.snippet && <div className="mt-1 whitespace-pre-wrap text-slate-700">{e.snippet}</div>}
                </div>
              ))}
            </div>
          </Card>

          <Card title={`Crawled pages (${j.pages.length})`}>
            <div className="-mx-5 overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-200 uppercase tracking-wide text-slate-500">
                  <tr>{["Depth", "Type", "URL", "Status", "Quality", ...(PUBLIC_MODE ? [] : ["Tier", "Credits"]), "Note"].map((h) => <th key={h} className="px-5 py-2 font-medium">{h}</th>)}</tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {j.pages.map((p) => (
                    <tr key={p.id}>
                      <td className="px-5 py-2 tabular-nums">{p.depth ?? "–"}</td>
                      <td className="px-5 py-2">{p.page_type}</td>
                      <td className="max-w-xs truncate px-5 py-2"><a href={p.url} target="_blank" rel="noreferrer" className="text-sky-700 hover:underline" title={p.link_text ?? ""}>{p.url}</a></td>
                      <td className="px-5 py-2">{p.http_status ?? "–"}</td>
                      <td className="px-5 py-2"><Pill tone={p.content_quality === "ok" ? "good" : p.content_quality === "blocked" ? "bad" : "warn"}>{label(p.content_quality)}</Pill></td>
                      {!PUBLIC_MODE && <td className="px-5 py-2">{p.fetch_tier ?? "–"}</td>}
                      {!PUBLIC_MODE && <td className="px-5 py-2 tabular-nums">{p.credits_used}</td>}
                      <td className="max-w-xs truncate px-5 py-2 text-slate-500" title={PUBLIC_MODE ? "" : p.error ?? ""}>{p.discovered_via === "fallback_path" ? "fallback path (clicks unknown)" : PUBLIC_MODE ? "" : p.error ?? ""}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </>
      )}

      {!PUBLIC_MODE && d.history.length > 0 && <Card title={`Crawl history (${d.history.length})`}>
        <table className="w-full text-left text-xs">
          <thead className="text-slate-500"><tr>{["Job", "Started", "Status", "Pages", "Score", "Credits"].map((h) => <th key={h} className="py-1 font-medium">{h}</th>)}</tr></thead>
          <tbody>{d.history.map((h) => (
            <tr key={h.id} className="border-t border-slate-100">
              <td className="py-1">#{h.id}</td><td>{h.started_at ? new Date(h.started_at).toLocaleString() : "–"}</td>
              <td><Pill tone={statusTone(h.status ?? "")}>{label(h.status ?? "")}</Pill></td><td>{h.pages_crawled}</td>
              <td>{h.score?.total ?? "–"}{h.score?.provisional ? " (prov.)" : ""}</td><td>{h.credits_used}</td>
            </tr>))}</tbody>
        </table>
      </Card>}
    </main>
  );
}
