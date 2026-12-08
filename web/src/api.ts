// Thin typed client for the FastAPI backend.
/* eslint-disable @typescript-eslint/no-explicit-any */

export type Platform = "telegram" | "youtube";

export interface Investigation {
  id: number;
  name: string;
  topic: { keywords: string[]; hashtags: string[]; entities: string[]; terms?: string[] };
  start_date: string;
  end_date: string;
  platforms: Platform[];
  options: Record<string, any>;
  mode: "live" | "demo";
  status: "queued" | "collecting" | "analyzing" | "completed" | "failed";
  stage: string | null;
  progress: number;
  error: string | null;
  stats: Record<string, any>;
  analysis_meta: Record<string, any>;
  created_at: string;
  updated_at: string;
  running?: boolean;
  log?: LogEntry[];
  has_ground_truth?: boolean;
  items?: number;
  narratives?: number;
  claims?: number;
  clusters?: number;
  run?: { started_at?: string; finished_at?: string; elapsed_s?: number; collection_s?: number; analysis_s?: number; kind: string; approx?: boolean } | null;
}

export interface LogEntry { ts: string; platform: string | null; level: string; message: string }

export interface Item {
  id: number;
  platform: Platform;
  item_type: "tg_message" | "yt_video" | "yt_comment" | "yt_reply";
  external_id: string;
  title: string | null;
  text: string;
  lang: string | null;
  published_at: string;
  url: string | null;
  views: number | null;
  likes: number | null;
  comment_count: number | null;
  forwards: number | null;
  reply_count: number | null;
  fwd_from: any;
  media: any;
  links: string[];
  parent_item_id: number | null;
  is_synthetic: number;
  quality_flag: string | null;
  account_id: number | null;
  account_name: string | null;
  account_handle: string | null;
  account_url: string | null;
  account_kind: string | null;
  account_is_reference: number | null;
  account_avatar: string | null;
  container_name: string | null;
  narrative_id: number | null;
  narrative_title: string | null;
  similarity?: number | null;
}

export interface AssessmentSource {
  name: string; title: string; url: string | null; item_id: number | null; date: string | null; kind: string;
  stance: string; rating: string | null; role: string; recognised: boolean;
  outlet?: string | null; snippet?: string | null; article_excerpt?: string | null; quote?: string | null; stance_method?: string | null; origin?: string | null;
  decisive?: boolean | null; reviewed_claim?: string | null; claimant?: string | null;
  search?: { how: string; query?: string; engine?: string; from?: string; to?: string; candidates?: number; pool?: number; claim_query?: string; via?: string } | null;
}
export interface NarrativeAssessment {
  bucket: "misleading" | "supported" | "partly" | "unverified" | "opinion" | "none";
  label: string; tone: string; counts: Record<string, number>; summary: string;
  points?: { claim_id: number; text: string; verdict: string; confidence_label: string | null; check_worthy: boolean;
    reason: string; sources: AssessmentSource[] }[];
}

export interface Narrative {
  assessment?: NarrativeAssessment;
  id: number;
  title: string;
  summary: string;
  category: string;
  key_claims: { text: string; source_item_ids: number[]; grounding_score: number }[];
  top_terms: string[];
  method: "llm" | "deterministic";
  model: string | null;
  size: number;
  first_seen: string;
  last_seen: string;
  platforms: Record<string, number>;
  engagement: number;
  trend: {
    daily: Record<string, number>; emerging: boolean; last_day_count: number; prev_daily_mean: number;
    kind?: "storyline" | "audience"; merged_titles?: string[];
    engagement?: { views: number | null; likes_reactions: number | null; forwards: number | null;
      comments_replies: number | null; interactions: number; items_with_metrics: number };
  };
  representative_ids: number[];
  accounts?: number;
  claims?: number;
}

export interface Evidence {
  kind: "fact_check" | "reference_source" | "news_report" | "corpus_contradiction";
  source_name?: string;
  url?: string | null;
  title?: string;
  reviewed_claim?: string;
  claimant?: string;
  rating?: string;
  date?: string;
  quote?: string;
  stance: string;
  stance_method: string;
  match_score?: number;
  item_id?: number;
  snippet?: string;
  origin?: string;
  search?: { how: string; query?: string; engine?: string; from?: string; to?: string; candidates?: number; pool?: number; claim_query?: string; via?: string } | null;
  is_synthetic?: boolean;
  decisive?: boolean;
  agrees_with_verdict?: boolean;
}

export interface Claim {
  id: number;
  narrative_id: number | null;
  narrative_title: string | null;
  text: string;
  item_ids: number[];
  extraction_method: string;
  check_worthy: number;
  verdict: string;
  confidence: number;
  confidence_label: string;
  explanation: string;
  framing_flags: { flag: string; triggers: string[]; method: string }[];
  evidence: Evidence[];
  assessment_method: string;
  spread?: number;
  items?: Item[];
}

export interface Account {
  id: number;
  platform: Platform;
  kind: string;
  display_name: string | null;
  handle: string | null;
  url: string | null;
  created_at: string | null;
  created_at_source: string | null;
  followers: number | null;
  avatar_url: string | null;
  avatar_hash: string | null;
  is_reference: number;
  is_synthetic: number;
  items: number;
  cluster_id?: number | null;
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...init });
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`;
    try {
      const j = await r.json();
      msg = j.detail ?? msg;
    } catch { /* ignore */ }
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  return r.json();
}

const qs = (p: Record<string, any>) => {
  const s = new URLSearchParams();
  Object.entries(p).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== "") s.set(k, String(v)); });
  const t = s.toString();
  return t ? `?${t}` : "";
};

const base = (id: number) => `/api/investigations/${id}`;

export const api = {
  status: () => req<any>("/api/system/status"),
  telegramCheck: () => req<any>("/api/system/telegram-check"),
  aiCheck: () => req<{ ok: boolean; model: string; detail: string }>("/api/system/ai-check"),
  youtubeCheck: () => req<any>("/api/system/youtube-check"),
  llmCalls: (investigation_id?: number) => req<any[]>(`/api/system/llm-calls${qs({ investigation_id })}`),
  list: () => req<Investigation[]>("/api/investigations"),
  create: (body: any) => req<{ id: number }>("/api/investigations", { method: "POST", body: JSON.stringify(body) }),
  createDemo: (use_llm: boolean) => req<{ id: number }>(`/api/investigations/demo${qs({ use_llm })}`, { method: "POST" }),
  get: (id: number) => req<Investigation>(base(id)),
  changeDates: (id: number, body: { start_date: string; end_date: string; action: "preview" | "recollect" | "reanalyse"; timezone?: string }) =>
    req<DatesChange>(`${base(id)}/dates`, { method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json" } }),
  rerun: (id: number, p: { collect?: boolean; use_llm?: boolean }) =>
    req<any>(`${base(id)}/rerun${qs(p)}`, { method: "POST" }),
  canResume: (id: number) => req<{ resumable: boolean; from: string | null; kept: string[] | null }>(`${base(id)}/resume`),
  resume: (id: number) => req<any>(`${base(id)}/resume`, { method: "POST" }),
  recheckClaims: (id: number) => req<any>(`${base(id)}/recheck-claims`, { method: "POST" }),
  redecide: (id: number) => req<{ ok: boolean; claims: number; changed: any[] }>(`${base(id)}/redecide`, { method: "POST" }),
  remove: (id: number) => req<any>(base(id), { method: "DELETE" }),
  overview: (id: number) => req<any>(`${base(id)}/overview`),
  items: (id: number, p: Record<string, any>) => req<{ total: number; page: number; page_size: number; items: Item[] }>(`${base(id)}/items${qs(p)}`),
  item: (id: number, itemId: number) => req<any>(`${base(id)}/items/${itemId}`),
  accounts: (id: number, p: Record<string, any> = {}) => req<Account[]>(`${base(id)}/accounts${qs(p)}`),
  narratives: (id: number) => req<Narrative[]>(`${base(id)}/narratives`),
  narrative: (id: number, nid: number) => req<any>(`${base(id)}/narratives/${nid}`),
  claims: (id: number, verdict?: string) => req<Claim[]>(`${base(id)}/claims${qs({ verdict })}`),
  claim: (id: number, cid: number) => req<Claim>(`${base(id)}/claims/${cid}`),
  coordination: (id: number) => req<any>(`${base(id)}/coordination`),
  pair: (id: number, a: number, b: number) => req<any>(`${base(id)}/coordination/pair${qs({ a, b })}`),
  propagation: (id: number, narrative_id?: number) => req<any>(`${base(id)}/propagation${qs({ narrative_id })}`),
  evaluation: (id: number) => req<any>(`${base(id)}/evaluation`),
};

export const exportUrls = (id: number) => ({
  json: (scope = "full") => `${base(id)}/export.json${qs({ scope })}`,
  csv: (table: string) => `${base(id)}/export.csv${qs({ table })}`,
  report: (scope = "full", download = false) => `${base(id)}/report.html${qs({ scope, download: download || undefined })}`,
});

export interface DatesChange { old: [string, string]; new: [string, string]; widens: boolean; outside: number;
  outside_top: number; total: number; note: string; changed: boolean }
