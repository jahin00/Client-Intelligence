export interface Project {
  id: string;
  name: string;
  client_name: string;
  industry: string;
  website_url: string | null;
  status: string;
  tokens_used: number;
  token_budget: number;
  updated_at: string;
  brand?: { primary_color?: string; company_name?: string; footer?: string };
  reaudit_days?: number;
  last_audit_at?: string | null;
  share_token?: string | null; // always null: tokens are hashed, shown once at creation
  share_link_active?: boolean;
  lifecycle_stage?: string;
  allowed_transitions?: string[];
  valid_until?: string | null;
  is_demo?: boolean;
  lost_at?: string | null;
  lost_reason?: string;
  sent_at?: string | null;
  first_viewed_at?: string | null;
  accepted_at?: string | null;
  revision_count?: number;
  sent_proposal_version?: number | null;
}

export interface LifecycleEventRow {
  from_stage: string | null;
  to_stage: string;
  actor: string;
  note: string;
  at: string;
}

export interface Lifecycle {
  project_id: string;
  stage: string;
  allowed_transitions: string[];
  stages: string[];
  sent_at: string | null;
  first_viewed_at: string | null;
  view_count: number;
  accepted_at: string | null;
  revision_count: number;
  valid_until: string | null;
  lost_at: string | null;
  lost_reason: string;
  sent_proposal_version: number | null;
  events: LifecycleEventRow[];
}

export interface ProposalVersion {
  id: string;
  version: number;
  status: string;
  created_by: string;
  created_at: string;
  content_hash: string | null;
  approved_content_hash: string | null;
  generator: { provider?: string; model?: string | null } | null;
  markdown: string;
  approved_by: string | null;
  approved_at: string | null;
}

export interface Metric {
  definition_id: string;
  definition: string;
  unit: string;
  numerator: number;
  denominator: number;
  open_excluded: number;
  value: number | null;
}

export interface CohortRow {
  cohort: string;
  deals: number;
  sent: number;
  accepted: number;
  lost: number;
  open: number;
  win_rate: Metric;
  sent_to_accepted: Metric;
}

export interface Analytics {
  projects_total: number;
  demo_deals: number;
  synthetic_demo_data: boolean;
  by_stage: Record<string, number>;
  funnel: Record<string, number>;
  metrics: Record<string, Metric>;
  stage_conversion: { from_stage: string; to_stage: string; numerator: number; denominator: number; open_excluded: number; value: number | null }[];
  time_in_stage: Record<string, { median_days: number | null; completed_visits: number; open_visits: number }>;
  cohorts_by_sent_month: CohortRow[];
  cohorts_by_lead_month: CohortRow[];
  sent_value: { definition: string; numerator: number; denominator: number; unvalued_sent_deals: number; by_currency: Record<string, { deals: number; total: number }>; total: number | null; currency: string | null };
  coverage: Record<string, number | string>;
}

/** Plain-language error text: 409 gate bodies carry {message, allowed...}. */
export function plainError(e: unknown): string {
  const msg = e instanceof Error ? e.message : String(e);
  try {
    const parsed = JSON.parse(msg);
    if (parsed && typeof parsed.message === "string") return parsed.message;
  } catch {
    /* already plain text */
  }
  return msg;
}

export const stageLabel = (stage: string) => stage.replace(/_/g, " ");

export interface Artifact {
  id: string;
  kind: string;
  key: string;
  version: number;
  payload: Record<string, any>;
  confidence: number;
  source_ids: string[];
  status: string;
  created_by: string;
  approved_by: string | null;
  created_at: string;
}

export interface SceneData {
  nodes: { id: string; label: string; type: "problem" | "feature"; severity?: number; priority?: string; angle: number }[];
  timeline_weeks: number | null;
  cost_range: [number, number] | null;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

export async function api<T = any>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");
  let res: Response;
  try {
    res = await fetch(path, { ...init, headers });
  } catch {
    throw new ApiError(0, "Cannot reach the app. Close the window and open it again. If it keeps happening, see backend/data/app.log.");
  }
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(res.status, detail);
  }
  return res.json();
}

export interface Source {
  id: string;
  kind: string;
  name: string;
  meta: Record<string, any>;
  retrieved_at: string;
}

export interface DesktopResult { name: string; ok: boolean; detail: string }

/** Native file dialogs, available only inside the desktop window. Returns null in a normal browser. */
export async function desktopApi(): Promise<any | null> {
  const w = window as any;
  if (w.pywebview?.api) return w.pywebview.api;
  await new Promise<void>((resolve) => {
    const done = () => resolve();
    window.addEventListener("pywebviewready", done, { once: true });
    setTimeout(done, 1500);
  });
  return (window as any).pywebview?.api ?? null;
}

export const apiJson = <T = any>(path: string, method: string, body?: unknown) =>
  api<T>(path, { method, body: body === undefined ? undefined : JSON.stringify(body) });

/** Download a file produced by the API (proposal exports). Uses the same error handling as `api`. */
export async function downloadFile(path: string, method: string, filename: string): Promise<void> {
  const res = await fetch(path, { method });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      /* non-JSON */
    }
    throw new ApiError(res.status, String(detail));
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}
