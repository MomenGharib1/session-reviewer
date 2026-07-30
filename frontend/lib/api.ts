// Same-origin: these hit Next's own route handlers in app/api/sessions/,
// which attach the X-API-Key server-side and forward to FastAPI. The browser
// never sees the key, so there's no backend URL or credential to configure
// here — see lib/backend.ts.
const API_BASE = "";

export type SessionStatus =
  | "queued"
  | "downloading"
  | "transcribing"
  | "analyzing"
  | "complete"
  | "failed";

export interface CategoryScore {
  score: number;
  justification: string;
  evidence: string[];
  // Index-aligned with `evidence`: the original-language quote where it was
  // translated (Arabic session → English report), or "" where evidence is
  // natively English. Optional — reports made before this existed omit it.
  evidence_original?: string[];
}

export interface Report {
  overall_score: number;
  summary: string;
  detailed_scores: Record<string, number>;
  strengths: string[];
  weaknesses: string[];
  recommendations: string[];
  categories: Record<string, CategoryScore>;
}

export interface SessionStatusResponse {
  session_id: string;
  status: SessionStatus;
  source_url: string;
  language: string;
  error_message: string | null;
  duration_seconds: number | null;
  created_at: string;
  updated_at: string;
  report: Report | null;
}

export async function createSession(url: string, language: string): Promise<{ session_id: string; status: SessionStatus }> {
  const res = await fetch(`${API_BASE}/api/sessions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ url, language }),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Request failed (${res.status})`);
  }
  return res.json();
}

export async function getSession(sessionId: string): Promise<SessionStatusResponse> {
  const res = await fetch(`${API_BASE}/api/sessions/${sessionId}`, { cache: "no-store" });
  if (!res.ok) {
    throw new Error(`Failed to fetch session (${res.status})`);
  }
  return res.json();
}

export async function listSessions(limit = 50): Promise<SessionStatusResponse[]> {
  const res = await fetch(`${API_BASE}/api/sessions/list?limit=${limit}`, { cache: "no-store" });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Failed to load sessions (${res.status})`);
  }
  return res.json();
}

export const STATUS_LABELS: Record<SessionStatus, string> = {
  queued: "Queued",
  downloading: "Downloading",
  transcribing: "Transcribing",
  analyzing: "Analyzing",
  complete: "Complete",
  failed: "Failed",
};

/** Statuses where work is still expected to be happening. */
export const IN_PROGRESS: SessionStatus[] = ["queued", "downloading", "transcribing", "analyzing"];

export const CATEGORY_LABELS: Record<string, string> = {
  greeting: "Greeting",
  engagement: "Engagement",
  teaching_quality: "Teaching Quality",
  student_interaction: "Student Interaction",
  communication: "Communication",
  time_management: "Time Management",
  error_handling: "Error Handling",
  homework: "Homework",
};

export const CATEGORY_ORDER = Object.keys(CATEGORY_LABELS);
