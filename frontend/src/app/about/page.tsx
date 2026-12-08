import type { Metadata } from "next";
import Link from "next/link";
import { Card } from "@/components/ui";

export const metadata: Metadata = {
  title: "Methodology and limitations · HumanReach 500",
  description: "How the HumanReach 500 study observed publicly accessible customer-support paths, how scores work, and what the results do not show.",
};

const STATUSES: [string, string][] = [
  ["Completed", "Page crawl, chat inspection, a conclusive phone search and a score all finished."],
  ["Partial", "Research finished, but at least one step was incomplete (for example the chat widget could not be opened)."],
  ["Blocked", "A CAPTCHA, robots.txt rule or sign-in wall prevented a step. Access controls were respected and never bypassed. Blocked results are not evidence that support is missing."],
  ["Failed", "The website could not be fetched through the research proxy. Failed results are not evidence that support is missing."],
  ["Skipped", "The official website could not be reached during the pre-crawl validity check, so the brand was not researched."],
];

const POINTS: [string, string, string][] = [
  ["Phone", "30", "A general customer-support number earns full points (30 when visible within 1 click, fewer for deeper or link-only numbers). Department-specific lines earn half. Sales, legal or corporate numbers earn nothing. No support number on at least 2 inspected support/contact pages scores 0."],
  ["Human option", "35", "A human-agent option visible in an opened chat widget earns 25–35 depending on clicks; a human option only stated in page text earns 20. An AI assistant on its own never counts as human support."],
  ["Chat", "20", "A chat widget that opens without sign-in earns 12–20 depending on clicks; a widget that requires sign-in earns 8; no widget found by browser inspection scores 0."],
  ["Disclosure", "15", "5 each for a contact/support page within 2 clicks, at least two published support channel types, and an opened widget that discloses its AI (or shows no undisclosed AI)."],
];

export default function About() {
  return (
    <main className="mx-auto w-full max-w-4xl space-y-6 px-6 py-8">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Methodology and limitations</h1>
        <p className="mt-2 text-sm text-slate-600">
          HumanReach 500 is an observational study of how easily a customer can find a route to human support on the public
          websites of 500 large US consumer brands. Data was collected on 7–8 December 2026; results are a snapshot as of
          8 December 2026 and websites may have changed since.
        </p>
      </div>

      <Card title="What was observed">
        <ul className="list-disc space-y-1.5 pl-5 text-sm text-slate-700">
          <li>Each brand&apos;s official homepage and up to 10 public support or contact pages, at most 2 clicks deep.</li>
          <li>The first screen of any chat widget, opened by an automated browser. Nothing was typed, no messages were sent and no agent was contacted.</li>
          <li>Published phone numbers, with the page each was found on, classified as general support, department-specific, sales, legal/corporate or not verified.</li>
          <li>No sign-in, forms, purchases or calls. CAPTCHA, robots.txt and sign-in restrictions were respected and recorded, never bypassed.</li>
        </ul>
      </Card>

      <Card title="Research statuses">
        <dl className="space-y-2 text-sm">
          {STATUSES.map(([k, v]) => (
            <div key={k} className="grid gap-1 sm:grid-cols-4"><dt className="font-medium text-slate-800">{k}</dt><dd className="text-slate-700 sm:col-span-3">{v}</dd></div>
          ))}
        </dl>
      </Card>

      <Card title="How the HumanReach score works (version 2)">
        <p className="text-sm text-slate-700">
          The score has four components worth 100 points in total. A component that could not be assessed from public evidence
          is left unscored. It earns no points and loses none; it is removed from the maximum instead. Such scores are marked{" "}
          <b>provisional</b> and shown as points out of the assessable maximum (for example &ldquo;45 / 65&rdquo;). Provisional scores
          with different maximums are not directly comparable.
        </p>
        <p className="mt-2 text-sm text-slate-700">
          <b>Averages.</b> Dashboard and industry averages first convert each brand&apos;s score to a percentage of the points that
          could be assessed for it (points earned ÷ assessable points × 100), then take the mean. They include completed and
          partial brands with an assessable score; partial brands&apos; scores are provisional. Blocked and failed brands are excluded,
          as are brands where nothing could be assessed. An average describes observed reachability in the inspected public pages,
          not customer-service quality, and the results are not a ranking. The stored scores are unchanged.
        </p>
        <div className="-mx-5 mt-3 overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 text-xs uppercase tracking-wide text-slate-600">
              <tr><th className="px-5 py-2 font-medium">Component</th><th className="px-5 py-2 font-medium">Max</th><th className="px-5 py-2 font-medium">How points are earned</th></tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {POINTS.map(([c, m, d]) => (
                <tr key={c}><td className="px-5 py-2 font-medium">{c}</td><td className="px-5 py-2 tabular-nums">{m}</td><td className="px-5 py-2 text-slate-700">{d}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="mt-3 text-xs text-slate-600">
          &ldquo;Not verified&rdquo; means the evidence could not establish a value; it is not a negative finding. &ldquo;None found&rdquo;
          describes only the pages and first widget screen that were inspected.
        </p>
      </Card>

      <Card title="Limitations">
        <ul className="list-disc space-y-1.5 pl-5 text-sm text-slate-700">
          <li>The study does not measure customer-service quality, wait times, agent response times or outcomes.</li>
          <li>At most 10 pages per brand were inspected, so a number or widget deeper in a site may have been missed.</li>
          <li>Only the first chat-widget screen was inspected; human options that appear later in a conversation are not captured.</li>
          <li>Classifications in the 500-brand expansion are automatic. The manual evidence review used for the initial 10 brands was not repeated, and most scores are provisional.</li>
          <li>Blocked (113) and failed (14) brands have little or no evidence. Their scores are partial or empty and should not be ranked against completed brands.</li>
          <li>Four brands were skipped because their websites could not be reached during the check.</li>
          <li>The score is a research metric, not a legal or regulatory compliance determination.</li>
        </ul>
      </Card>

      <Card title="Independence">
        <p className="text-sm text-slate-700">
          This is independent research. The companies named did not participate in, review or endorse it. Company names are
          used only to identify the websites observed; trademarks belong to their owners. Screenshots show public web pages as
          they appeared when collected. Screenshots and captured pages are kept in the private research archive; the public
          dashboard and CSV give the source URL of every finding, with e-mail addresses masked.
        </p>
      </Card>

      <p className="text-sm"><Link href="/" className="text-sky-700 hover:underline">← Back to results</Link></p>
    </main>
  );
}
