import type { ReactNode } from "react";

export function Card({ title, children, right, className = "" }:
  { title?: ReactNode; children: ReactNode; right?: ReactNode; className?: string }) {
  return (
    <section className={`rounded-xl border border-slate-200 bg-white shadow-sm ${className}`}>
      {title && (
        <header className="flex items-center justify-between border-b border-slate-100 px-5 py-3">
          <h2 className="text-sm font-semibold text-slate-800">{title}</h2>
          {right}
        </header>
      )}
      <div className="p-5">{children}</div>
    </section>
  );
}

export function Stat({ label, value, sub }: { label: string; value: ReactNode; sub?: ReactNode }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-sm">
      <div className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</div>
      <div className="mt-1 text-2xl font-semibold tabular-nums text-slate-900">{value}</div>
      {sub && <div className="mt-0.5 text-xs text-slate-500">{sub}</div>}
    </div>
  );
}

const TONES = {
  good: "bg-emerald-50 text-emerald-700 ring-emerald-200",
  warn: "bg-amber-50 text-amber-800 ring-amber-200",
  bad: "bg-rose-50 text-rose-700 ring-rose-200",
  info: "bg-sky-50 text-sky-700 ring-sky-200",
  muted: "bg-slate-50 text-slate-600 ring-slate-200",
} as const;
export type Tone = keyof typeof TONES;

export function Pill({ tone = "muted", children, title }: { tone?: Tone; children: ReactNode; title?: string }) {
  return (
    <span title={title}
      className={`inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${TONES[tone]}`}>
      {children}
    </span>
  );
}

export function statusTone(s: string | null | undefined): Tone {
  if (!s) return "muted";
  if (["completed", "opened"].includes(s)) return "good";
  if (["partial", "auth_required", "launcher_not_found", "running", "queued"].includes(s)) return "warn";
  if (["failed", "blocked"].includes(s)) return "bad";
  return "muted";
}

export const label = (s: string | null | undefined) => (s ? s.replace(/_/g, " ") : "unknown");

/** Unknown values are shown as "Not verified", never as No/0. */
export function Unknown() {
  return <span className="text-slate-400" title="Not verified - no evidence collected">Not verified</span>;
}
