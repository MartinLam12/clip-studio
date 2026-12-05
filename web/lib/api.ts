// Typed client for the FastAPI backend (docs/SPEC.md "API and routes").
// Every call goes through the same-origin /api proxy (next.config.ts).
// Types are hand-written to match backend/app/main.py and generations.py.

import type { Interval } from "./timestamps";

export const API = "/api";

export const FINAL_STATES = ["completed", "partial", "empty", "failed", "cancelled"] as const;
export type GenerationState = "queued" | "running" | (typeof FINAL_STATES)[number];
export type ClipStatus = "queued" | "packaging" | "rendering" | "ready" | "needs_attention" | "failed" | "cancelled";

export type JobErrorInfo = {
  job_id: string;
  stage: string;
  clip_id: string | null;
  code: string | null;
  message: string | null;
  status: string;
};

export type Generation = {
  id: string;
  vod_id: string;
  source_url: string | null;
  mode: "auto" | "manual";
  state: GenerationState;
  stage: string;
  counts: { selected: number; ready: number; warning: number; failed: number };
  errors: JobErrorInfo[];
  created_at: number;
  finished_at: number | null;
};

export type Warning = { code: string; message?: string } & Record<string, unknown>;

export type ClipItem = {
  id: string;
  rank: number;
  status: ClipStatus;
  start_ms: number;
  end_ms: number;
  hook_text: string | null;
  preset: string | null;
  revision: number | null;
  warnings: (Warning | string)[];
  error: { stage: string; code: string | null; message: string | null } | null;
  render: { id: string; spec_revision: number; url: string } | null;
  export: { id: string; status: string; url: string | null } | null;
};

export type Profile = {
  id: string;
  name: string;
  confirmed: boolean;
  rights_confirmed_at: number | null;
  default_preset: string | null;
};

export type GenerationRequest = {
  source_url: string;
  permission_confirmed: boolean;
  mode: "manual";
  intervals: Interval[];
  overrides?: { profile_id: string };
};

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public retryable = false,
  ) {
    super(message);
  }
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API}${path}`, { cache: "no-store", ...init });
  } catch {
    throw new ApiError(0, "network", "Could not reach the Clip Studio API. Is the backend running?", true);
  }
  const text = await res.text();
  let body: unknown = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    /* not JSON: the proxy's own error page, e.g. backend down */
  }
  if (!res.ok) {
    const b = (body ?? {}) as { code?: string; message?: string; retryable?: boolean };
    const fallback = res.status >= 500 ? "The API is not responding. Is the backend running?" : `Request failed (${res.status})`;
    throw new ApiError(res.status, b.code ?? "http_error", b.message ?? fallback, b.retryable ?? res.status >= 500);
  }
  return body as T;
}

export function createGeneration(req: GenerationRequest, idempotencyKey: string) {
  return call<{ generation_id: string; vod_id: string; created: boolean }>("/generations", {
    method: "POST",
    headers: { "Content-Type": "application/json", "Idempotency-Key": idempotencyKey },
    body: JSON.stringify(req),
  });
}

export function listGenerations(limit = 10) {
  return call<{ generations: Generation[]; next_offset: number | null }>(`/generations?limit=${limit}`);
}

export function getGeneration(id: string) {
  return call<Generation>(`/generations/${encodeURIComponent(id)}`);
}

export function getClips(id: string) {
  return call<{ generation_id: string; clips: ClipItem[] }>(`/generations/${encodeURIComponent(id)}/clips`);
}

export function listProfiles() {
  return call<{ profiles: Profile[] }>("/profiles");
}

/** A backend-relative file URL (/renders/..., /exports/...) as a browser URL. */
export function fileUrl(path: string): string {
  return `${API}${path}`;
}

export function isFinal(state: string): boolean {
  return (FINAL_STATES as readonly string[]).includes(state);
}
