// Typed client for the FastAPI backend (docs/SPEC.md "API and routes").
// Every call goes through the same-origin /api proxy (next.config.ts).
// Types are hand-written to match backend/app/main.py and generations.py.

import type { Rect } from "./rects";
import type { ClipSpec, LayoutInfo, VideoRange } from "./specEdit";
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
  /** POST /generations/{id}/retry has failed or interrupted items to run again. */
  retryable: boolean;
  /** The streamer profile packaging uses for this generation, if any. */
  profile: { id: string; name: string; confirmed: boolean } | null;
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
  /** This clip's failed package, render or export job: per-clip regenerate retries it. */
  retry: { job_id: number; stage: string } | null;
};

export type PresetId = "stacked-facecam" | "talking-head" | "safe-fit-blur";

export type Profile = {
  id: string;
  name: string;
  face_rect: Rect | null;
  game_rect: Rect | null;
  source_width: number | null;
  source_height: number | null;
  default_preset: PresetId | null;
  language: string | null;
  credit: string;
  campaign_notes: string;
  confirmed: boolean;
  rights_confirmed_at: number | null;
  /** Newest VOD linked to this profile with fetched video (for setup frames). */
  frames_vod_id: string | null;
};

export type ProfileFields = {
  name?: string;
  face_rect?: Rect | null;
  game_rect?: Rect | null;
  source_width?: number | null;
  source_height?: number | null;
  default_preset?: PresetId | null;
  credit?: string;
  campaign_notes?: string;
  confirmed?: boolean;
  rights_confirmed?: boolean;
};

export type Frame = { t_ms: number; asset_id: string; width: number; height: number; image: string };

export type PostClip = {
  id: string;
  generation_id: string;
  status: ClipStatus;
  rank: number | null;
  start_ms: number | null;
  end_ms: number | null;
  hook_text: string | null;
  source_url: string | null;
};

export type Post = {
  id: string;
  clip_id: string;
  platform: string;
  url: string;
  posted_at: number;
  views: number | null;
  views_checked_at: number | null;
  notes: string;
  clip: PostClip | null;
};

export type PostFields = {
  platform?: string;
  url?: string;
  posted_at?: number;
  views?: number | null;
  notes?: string;
};

type RequestBase = {
  source_url: string;
  permission_confirmed: boolean;
  overrides?: { profile_id: string };
};

/** Manual: your timestamps. Auto: the scorer picks up to 12 ranked moments. */
export type GenerationRequest =
  | (RequestBase & { mode: "manual"; intervals: Interval[] })
  | (RequestBase & { mode: "auto" });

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

const NETWORK_ERROR = "Could not reach the Clip Studio API. Is the backend running?";
const MUTATING = new Set(["POST", "PUT", "PATCH", "DELETE"]);
const CSRF_CODES = new Set(["csrf_missing", "csrf_invalid"]);

// The API wants this session's CSRF token on every mutation (GET /session sets
// the session cookie and returns the token). Fetched once and shared; fetched
// again if the API rejects it, e.g. after the backend restarted.
let csrfToken: Promise<string> | null = null;

function getCsrfToken(): Promise<string> {
  if (!csrfToken) {
    csrfToken = fetch(`${API}/session`, { cache: "no-store", credentials: "same-origin" })
      .then(async (res) => {
        const body = (await res.json().catch(() => null)) as { csrf_token?: string } | null;
        if (!res.ok || !body?.csrf_token) throw new ApiError(res.status, "csrf_unavailable", "Could not start an API session.", true);
        return body.csrf_token;
      })
      .catch((e) => {
        csrfToken = null;
        throw e instanceof ApiError ? e : new ApiError(0, "network", NETWORK_ERROR, true);
      });
  }
  return csrfToken;
}

async function send(path: string, init: RequestInit | undefined, mutating: boolean): Promise<Response> {
  const headers = new Headers(init?.headers);
  if (mutating) headers.set("X-CSRF-Token", await getCsrfToken());
  try {
    return await fetch(`${API}${path}`, { cache: "no-store", credentials: "same-origin", ...init, headers });
  } catch {
    throw new ApiError(0, "network", NETWORK_ERROR, true);
  }
}

async function isCsrfRejection(res: Response): Promise<boolean> {
  if (res.status !== 403) return false;
  const body = (await res.clone().json().catch(() => null)) as { code?: string } | null;
  return CSRF_CODES.has(body?.code ?? "");
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const mutating = MUTATING.has((init?.method ?? "GET").toUpperCase());
  let res = await send(path, init, mutating);
  if (mutating && (await isCsrfRejection(res))) {
    csrfToken = null; // stale (backend restarted) or no session cookie yet: one fresh try
    res = await send(path, init, mutating);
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

/** Stop new jobs and the running one; ready clips stay. 409 `wrong_state` once it has ended. */
export function cancelGeneration(id: string) {
  return call<Generation>(`/generations/${encodeURIComponent(id)}/cancel`, { method: "POST" });
}

/** Retry failed or interrupted items only. 409 `nothing_to_retry`, or `wrong_state` when cancelled. */
export function retryGeneration(id: string) {
  return call<{ generation_id: string; retried: { job_id: number; stage: string; clip_id: string | null }[]; generation: Generation }>(
    `/generations/${encodeURIComponent(id)}/retry`,
    { method: "POST" },
  );
}

export function listProfiles() {
  return call<{ profiles: Profile[] }>("/profiles");
}

const JSON_HEADERS = { "Content-Type": "application/json" };

export function getProfile(id: string) {
  return call<Profile>(`/profiles/${encodeURIComponent(id)}`);
}

/** `vod_id`: the VOD the setup started from; linked to the new profile if it has none. */
export function createProfile(fields: ProfileFields & { name: string; vod_id?: string }) {
  return call<Profile>("/profiles", { method: "POST", headers: JSON_HEADERS, body: JSON.stringify(fields) });
}

export function patchProfile(id: string, fields: ProfileFields) {
  return call<Profile>(`/profiles/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers: JSON_HEADERS,
    body: JSON.stringify(fields),
  });
}

/** Three frames spread over the VOD's fetched video. */
export function getFrames(vodId: string) {
  return call<{ vod_id: string; frames: Frame[] }>(`/vods/${encodeURIComponent(vodId)}/frames`);
}

/** Every post, newest first (follows the API's pages). */
export async function listAllPosts(): Promise<Post[]> {
  const out: Post[] = [];
  let offset: number | null = 0;
  while (offset !== null) {
    const page: { posts: Post[]; next_offset: number | null } = await call(`/posts?limit=200&offset=${offset}`);
    out.push(...page.posts);
    offset = page.next_offset;
  }
  return out;
}

export function createPost(clipId: string, fields: PostFields & { platform: string; url: string }) {
  return call<Post>(`/clips/${encodeURIComponent(clipId)}/posts`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(fields),
  });
}

export function patchPost(id: string, fields: PostFields) {
  return call<Post>(`/posts/${encodeURIComponent(id)}`, {
    method: "PATCH",
    headers: JSON_HEADERS,
    body: JSON.stringify(fields),
  });
}

// --- editor (GET /clips/{id}, POST /clips/{id}/specs) ---------------------

export type RenderInfo = {
  id: string;
  spec_revision: number;
  kind: string;
  status: "pending" | "running" | "ready" | "failed" | "cancelled";
  job_id: number | null;
  error: { job_id: number; status: string; code: string | null; message: string | null } | null;
  url: string | null;
  created_at: number;
};

export type RevisionSummary = {
  preset: PresetId | null;
  start_ms: number | null;
  end_ms: number | null;
  length_ms: number;
  hook_text: string | null;
  words: number;
};

export type ClipDetail = {
  id: string;
  generation_id: string;
  status: ClipStatus;
  current_revision: number | null;
  warnings: (Warning | string)[];
  /** The layout decision made at packaging: preset, reason and any face/gameplay boxes. */
  layout: (NonNullable<LayoutInfo> & { preset?: string; reason?: string }) | null;
  spec: ClipSpec | null;
  /** VOD-time range of the pinned file's video frames, if probed: the trim limits. */
  video_range: VideoRange;
  ready_render: RenderInfo | null;
  current_render: RenderInfo | null;
  edit_error: { stage: string; code: string | null; message: string | null } | null;
  revisions: { revision: number; content_hash: string; created_at: number; summary: RevisionSummary }[];
  renders: RenderInfo[];
};

export function getClip(id: string) {
  return call<ClipDetail>(`/clips/${encodeURIComponent(id)}`);
}

export function getClipRevision(id: string, revision: number) {
  return call<{ clip_id: string; revision: number; spec: ClipSpec }>(`/clips/${encodeURIComponent(id)}/specs/${revision}`);
}

/** 409 `stale_revision` when `baseRevision` is no longer current; nothing is stored then. */
export function saveClipSpec(id: string, baseRevision: number, spec: ClipSpec) {
  return call<{ clip_id: string; revision: number; render_id: string; job_id: number }>(`/clips/${encodeURIComponent(id)}/specs`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify({ base_revision: baseRevision, spec }),
  });
}

export function retryJob(jobId: number) {
  return call<{ job_id: number; retry_of: number }>(`/jobs/${jobId}/retry`, { method: "POST" });
}

/** A backend-relative file URL (/renders/..., /exports/...) as a browser URL. */
export function fileUrl(path: string): string {
  return `${API}${path}`;
}

export function isFinal(state: string): boolean {
  return (FINAL_STATES as readonly string[]).includes(state);
}
