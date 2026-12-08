"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { PUBLIC_MODE, get, type Job } from "@/lib/api";
import { Card, Pill, label, statusTone } from "@/components/ui";

export default function Crawls() {
  if (PUBLIC_MODE) {
    return (
      <main className="mx-auto w-full max-w-7xl space-y-4 px-6 py-8">
        <h1 className="text-2xl font-semibold text-slate-900">Crawl history</h1>
        <p className="text-sm text-slate-600">Operational crawl records are kept in the private research archive.{" "}
          <Link href="/" className="text-sky-700 hover:underline">Back to the results</Link></p>
      </main>
    );
  }
  return <CrawlHistory />;
}

function CrawlHistory() {
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { get<Job[]>("/api/crawls?limit=200").then(setJobs).catch((e) => setErr((e as Error).message)); }, []);
  return (
    <main className="mx-auto w-full max-w-7xl space-y-6 px-6 py-8">
      <h1 className="text-2xl font-semibold text-slate-900">Crawl history</h1>
      {err && <div className="text-rose-700">{err}</div>}
      <Card>
        <div className="-mx-5 overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 text-xs uppercase tracking-wide text-slate-500">
              <tr>{["Job", "Brand", "Batch", "Started", "Status", "Pages", "Chat", "Requests ok/failed", "Credits", "Score", "Failure reason"].map((h) => <th key={h} className="px-4 py-2 font-medium">{h}</th>)}</tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {(jobs ?? []).map((j) => (
                <tr key={j.id} className="hover:bg-slate-50">
                  <td className="px-4 py-2">#{j.id}</td>
                  <td className="px-4 py-2"><Link className="text-sky-700 hover:underline" href={`/brands/${j.brand_id}`}>{j.brand_name}</Link></td>
                  <td className="px-4 py-2 font-mono text-xs">{j.batch_id}</td>
                  <td className="px-4 py-2 text-xs">{j.started_at ? new Date(j.started_at).toLocaleString() : "–"}</td>
                  <td className="px-4 py-2"><Pill tone={statusTone(j.status)}>{label(j.status)}</Pill></td>
                  <td className="px-4 py-2 tabular-nums">{j.pages_crawled}</td>
                  <td className="px-4 py-2 text-xs">{label(j.interaction_status)}</td>
                  <td className="px-4 py-2 tabular-nums">{j.requests_ok}/{j.requests_failed}</td>
                  <td className="px-4 py-2 tabular-nums">{j.credits_used}</td>
                  <td className="px-4 py-2 tabular-nums">{j.score?.total ?? "–"}{j.score?.provisional ? "*" : ""}</td>
                  <td className="max-w-xs truncate px-4 py-2 text-xs text-slate-500" title={j.failure_reason ?? ""}>{j.failure_reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="mt-3 text-xs text-slate-500">* provisional score</p>
      </Card>
    </main>
  );
}
