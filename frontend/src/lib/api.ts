export const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
/** Public build (NEXT_PUBLIC_PUBLIC_MODE=true): hides crawl history, credits, batch internals and evidence files.
 *  Pair it with an API running PUBLIC_READ_ONLY=true, which enforces the same rules server-side. */
export const PUBLIC_MODE = process.env.NEXT_PUBLIC_PUBLIC_MODE === "true";
/** User-facing load error: no API URL, no server response text. */
export const LOAD_ERROR = "The research data could not be loaded. Please try again later.";

export type ScoreComponent = { points: number | null; max: number; basis: string; verified: boolean; classification?: string | null; status?: string };
export type Score = {
  total: number | null;
  provisional: boolean;
  version: string;
  breakdown: Record<"phone" | "human" | "chat" | "disclosure", ScoreComponent> & { unscored_points: number; assessable_points?: number };
  missing_evidence: string[];
  /** Derived for presentation: points that could be assessed, and points earned as % of them. */
  assessable_points?: number | null; pct_of_assessable?: number | null;
};

export type Job = {
  // Internal fields: present in the local research API, absent in the public read-only API.
  id?: number; brand_id?: number; brand_name?: string; batch_id?: string | null; status?: string;
  credits_used?: number; playwright_requests?: number; playwright_credits_estimated?: number;
  requests_ok?: number; requests_failed?: number; failure_reason?: string | null; robots_note?: string | null;
  page_crawl_status: string | null; interaction_status: string | null; pages_crawled: number;
  phone_number: string | null; phone_visible: boolean | null; phone_clicks: number | null;
  phone_source_url: string | null; chat_detected: boolean | null; chat_provider: string | null;
  chat_clicks: number | null; human_option_detected: boolean | null; human_option_verified: boolean | null;
  human_option_source: string | null; human_option_text: string | null; human_option_clicks: number | null;
  ai_disclosure_detected: boolean | null; ai_disclosure_text: string | null;
  support_page_urls: string[] | null; contact_page_urls: string[] | null;
  phone_classification: string | null; phone_department: string | null;
  ai_assistant_status: string | null; ai_assistant_name: string | null;
  human_option_status: string | null; limitations: Limitation[] | null; review_notes: string[] | null;
  started_at: string | null; finished_at: string | null; score: Score | null;
};

export type Limitation = { type: "captcha" | "robots" | "sign_in"; detail: string };

export type Brand = {
  id: number; name: string; industry: string | null; website: string; domain: string; homepage_url: string;
  active?: boolean; latest: Job | null; in_progress?: boolean;
  brand_key: string | null; industry_group: string | null; master_rank: number | null; phase: number | null;
  research_status: string | null; crawl_status?: string | null;
};

export type StatusCounts = Record<"completed" | "partial" | "blocked" | "failed" | "in_progress" | "interrupted" | "pending", number>;
export type BatchJob = {
  job_id: number; brand_id: number; brand: string | null; industry_group: string | null; research_status: string;
  crawl_status: string; credits_used: number; pages_crawled: number; resume_action: string | null;
  failure_reason: string | null;
};
export type Batch = {
  batch_id: string; batch_number: number; phase: number; label: string; status: "complete" | "incomplete" | "stopped";
  runner_status: string; stop_reason: string | null; started_at: string | null; finished_at: string | null;
  brands: number; counts: StatusCounts; resumable_jobs: number; credits_used: number;
  credits_per_brand: number | null; jobs?: BatchJob[];
};
export type Progress = {
  target_brands: number; master_list_brands: number; phase1_brands: number; completed: number; pending: number;
  in_progress: number; interrupted: number; partial: number; blocked: number; failed: number; researched: number;
  completion_pct: number; researched_pct: number; 
  // Internal (local research API only)
  credits_used_total?: number;
  avg_credits_per_completed_brand?: number | null; incomplete_batches?: string[]; batches?: Batch[];
  avg_credits_per_researched_brand?: number | null; phase2_credits?: number;
  credits_by_status?: Record<string, number>; credits_by_type?: Record<string, number>;
  budget?: { per_brand: number; per_batch: number; phase2_total: number };
  industries: ({ industry_group: string; total: number; researched: number; completion_pct: number } & StatusCounts)[];
};
export type MasterRow = {
  id: number; brand_key: string; master_rank: number; name: string; industry_group: string; industry: string | null;
  website: string; homepage_url: string; phase: number; research_status: string; crawl_status?: string;
  batch_id?: string | null; website_check: string | null; score: number | null; provisional: boolean | null;
  credits_used?: number | null; crawled_at: string | null;
};

export type Page = {
  id: number; url: string; page_type: string | null; depth: number | null; discovered_via: string | null;
  http_status: number | null; content_quality: string | null; title: string | null; fetched_at: string | null;
  // Internal (local research API only)
  parent_url?: string | null; link_text?: string | null; fetch_tier?: string | null; credits_used?: number;
  error?: string | null; html_path?: string | null;
};
export type Chat = {
  id: number; page_url: string; method: string; status: string; provider: string | null;
  page_depth: number | null; widget_clicks: number | null; clicks_to_human: number | null;
  visible_options: string[] | null; human_option_text: string | null; ai_disclosure_text: string | null;
  excluded_reason: string | null; screenshot_count?: number;
  // Internal (local research API only)
  detection_method?: string | null; launcher?: string | null; steps?: Record<string, unknown>[] | null;
  screenshots?: string[] | null; credits_used?: number | null; failure_reason?: string | null;
};
export type EvidenceItem = {
  finding: string; type: string; source_url: string; snippet: string | null; file_path?: string | null;
  captured_at: string | null;
};
export type CrawlDetail = Job & {
  pages: Page[]; channels: { type: string; value: string; label: string | null; source_url: string | null;
    clicks_from_homepage: number | null; confidence: number | null }[];
  chat_interactions: Chat[]; evidence: EvidenceItem[];
  score_versions: { version: string; total: number | null; provisional: boolean; unscored_points: number | null;
    phone: number | null; human: number | null; chat: number | null; disclosure: number | null }[];
};
export type BrandDetail = Omit<Brand, "latest" | "in_progress"> & { latest: CrawlDetail | null; history: Job[] };

export type Stats = {
  total_brands: number; crawled_brands: number; successful_brands: number; failed_brands: number;
  brands_with_visible_phone: number; brands_with_live_chat: number; brands_with_verified_human_option: number;
  brands_with_stated_human_option: number; provisional_scores: number;
  /** Mean of (points earned / assessable points x 100) over completed and partial brands with an assessable
   *  score. Blocked and failed brands are excluded. */
  average_score_pct: number | null;
  average_basis: { metric: string; brands_included: number; provisional_included: number;
    excluded: { blocked: number; failed: number; no_assessable_score: number } };
  industry_scores: { industry: string; average_score_pct: number; brands: number; provisional: number }[];
  /** Unique brands with at least one CAPTCHA, robots.txt or sign-in limitation. */
  brands_with_access_limit: number;
  pages_collected: number;
  // Internal (local research API only)
  credits_used_all_time?: number; crawl_running?: boolean;
  brands_with_general_phone: number; brands_with_department_phone_only: number; brands_with_ai_assistant: number;
  brands_with_captcha: number; brands_with_robots_limit: number; brands_with_sign_in_limit: number;
};

export async function get<T>(path: string): Promise<T> {
  const r = await fetch(`${API}${path}`, { cache: "no-store" });
  if (!r.ok) throw new Error(r.status === 404 ? "Not found." : LOAD_ERROR);
  return r.json();
}

export async function post<T>(path: string, body: unknown): Promise<T> {
  const r = await fetch(`${API}${path}`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (!r.ok) throw new Error(r.status === 404 ? "Not found." : LOAD_ERROR);
  return r.json();
}

/** Points earned as % of assessable points (presentation only; the stored score is unchanged). */
export function scorePct(s: Score | null | undefined): number | null {
  if (!s || s.total === null) return null;
  if (s.pct_of_assessable !== undefined && s.pct_of_assessable !== null) return s.pct_of_assessable;
  const ap = s.breakdown.assessable_points ?? 100 - s.breakdown.unscored_points;
  return ap > 0 ? Math.round((1000 * s.total) / ap) / 10 : null;
}

/** Blocked and failed brands are excluded from aggregates and sorted after the scored brands. */
export const EXCLUDED_FROM_AVERAGES = new Set(["blocked", "failed"]);

/** Evidence files are stored as "data/evidence/..." relative to the project root. */
export const evidenceUrl = (p: string) => `${API}/evidence/${p.replace(/^data\/evidence\//, "")}`;
