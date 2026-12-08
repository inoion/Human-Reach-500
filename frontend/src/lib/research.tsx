import type { Job } from "@/lib/api";
import { Pill, Unknown, type Tone } from "@/components/ui";

export const PHONE_CLASS: Record<string, [string, Tone]> = {
  general_support: ["General customer support", "good"],
  department_support: ["Department-specific", "info"],
  sales: ["Sales / ordering", "muted"],
  legal_corporate: ["Legal / corporate", "muted"],
  not_verified: ["Not verified", "muted"],
};
export const HUMAN_STATUS: Record<string, [string, Tone, string]> = {
  verified_in_chat: ["Verified in chat", "good", "A human-agent option (e.g. \"Talk to someone\") was visible inside an opened chat widget. No agent was contacted; an AI assistant alone never counts as human support."],
  stated_on_page: ["Stated on page", "info", "A page says a human can be reached; not confirmed inside a chat widget."],
  not_found_in_inspected: ["Not found in inspected content", "warn",
    "Not on the chat widget's first screen or crawled pages. Later chat screens were not inspected, so this does not show that human support is unavailable."],
  not_verified: ["Not verified", "muted", "No chat widget could be opened and no page statement was found."],
};
export const AI_STATUS: Record<string, [string, Tone]> = {
  observed_in_chat: ["AI assistant in chat", "info"],
  mentioned_on_page: ["AI assistant mentioned on page", "muted"],
  not_observed: ["No AI observed", "muted"],
  not_verified: ["Not verified", "muted"],
};
export const RESEARCH_STATUS: Record<string, [string, Tone, string]> = {
  completed: ["Completed", "good", "All research steps finished"],
  partial: ["Partial", "warn", "Finished, but a research step is incomplete"],
  blocked: ["Blocked", "bad", "CAPTCHA, robots.txt or sign-in prevented a step (never bypassed). Not evidence that support is missing."],
  failed: ["Failed", "bad", "The site could not be fetched. Not evidence that support is missing."],
  pending: ["Not researched", "muted", "Skipped: the official website failed the pre-crawl validity check"],
  in_progress: ["In progress", "info", "Running"],
  interrupted: ["Interrupted", "info", "Stopped before finishing"],
};

export function ResearchStatusPill({ s }: { s: string | null | undefined }) {
  const v = s ? RESEARCH_STATUS[s] : undefined;
  return <Pill tone={v ? v[1] : "muted"} title={v?.[2] ?? ""}>{v ? v[0] : (s ?? "Not researched")}</Pill>;
}

export const LIMIT_LABEL: Record<string, string> = { captcha: "CAPTCHA", robots: "robots.txt", sign_in: "Sign-in" };

export const supportPhone = (j: Job | null) =>
  !!j && (j.phone_classification === "general_support" || j.phone_classification === "department_support");

/** Phone filter bucket. */
export function phoneBucket(j: Job | null): string {
  if (!j) return "not_verified";
  if (j.phone_classification) return j.phone_classification;
  return j.phone_visible === false ? "none_found" : "not_verified";
}

/** Chat filter bucket. */
export function chatBucket(j: Job | null): string {
  if (!j) return "not_verified";
  if (j.interaction_status === "opened") return "opened";
  if (j.interaction_status === "blocked") return "blocked";
  if (j.chat_detected === false) return "none_found";
  if (j.chat_detected) return "detected_not_opened";
  return "not_verified";
}
export const CHAT_BUCKET: Record<string, string> = {
  opened: "Opened", blocked: "Blocked (CAPTCHA)", detected_not_opened: "Detected, not opened",
  none_found: "None found", not_verified: "Not verified",
};

export function HumanPill({ j }: { j: Job | null }) {
  const s = j?.human_option_status;
  if (!s || !HUMAN_STATUS[s]) return <Unknown />;
  const [text, tone, help] = HUMAN_STATUS[s];
  return <Pill tone={tone} title={`${help}${j?.human_option_text ? `\n“${j.human_option_text}”` : ""}`}>{text}</Pill>;
}

export function PhoneClassPill({ j }: { j: Job | null }) {
  const c = j?.phone_classification;
  if (!c) return null;
  const [text, tone] = PHONE_CLASS[c] ?? [c, "muted"];
  return <Pill tone={tone} title={j?.phone_department ?? ""}>{text}</Pill>;
}

export function Limits({ j }: { j: Job | null }) {
  const types = [...new Set((j?.limitations ?? []).map((l) => l.type))];
  if (!types.length) return <span className="text-xs text-slate-500">None recorded</span>;
  return (
    <div className="flex flex-wrap gap-1">
      {types.map((t) => (
        <Pill key={t} tone={t === "captcha" ? "bad" : "warn"}
          title={(j?.limitations ?? []).filter((l) => l.type === t).map((l) => l.detail).join("\n")}>
          {LIMIT_LABEL[t] ?? t}
        </Pill>
      ))}
    </div>
  );
}
