"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";

import { ApiError, createGeneration, listGenerations, listProfiles, type Generation, type Profile } from "@/lib/api";
import { statusLabel } from "@/lib/status";
import { formatTime, MAX_INTERVALS, parseIntervals } from "@/lib/timestamps";

const EXAMPLE = "1:02:03 - 1:02:40 he did not see that coming\n2:15:00 - 2:15:45";

export default function Home() {
  const router = useRouter();
  const [url, setUrl] = useState("");
  const [times, setTimes] = useState("");
  const [permission, setPermission] = useState(false);
  const [profileId, setProfileId] = useState("");
  const [profiles, setProfiles] = useState<Profile[]>([]);
  const [recent, setRecent] = useState<Generation[] | null>(null);
  const [recentError, setRecentError] = useState<string | null>(null);
  const [errors, setErrors] = useState<string[]>([]);
  const [submitting, setSubmitting] = useState(false);
  // One Idempotency-Key per distinct request: resending the same form after a
  // network error reuses it, so the API returns the same generation.
  const keyFor = useRef<{ payload: string; key: string } | null>(null);

  const parsed = useMemo(() => parseIntervals(times), [times]);

  useEffect(() => {
    listProfiles()
      .then((r) => setProfiles(r.profiles))
      .catch(() => setProfiles([]));
    listGenerations(10)
      .then((r) => setRecent(r.generations))
      .catch((e: ApiError) => setRecentError(e.message));
  }, []);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const problems: string[] = [];
    if (!url.trim()) problems.push("Paste a Twitch VOD URL");
    problems.push(...parsed.errors);
    if (!permission) problems.push("Confirm you have permission to clip this VOD");
    setErrors(problems);
    if (problems.length) return;

    const req = {
      source_url: url.trim(),
      permission_confirmed: true,
      mode: "manual" as const,
      intervals: parsed.intervals,
      ...(profileId ? { overrides: { profile_id: profileId } } : {}),
    };
    const payload = JSON.stringify(req);
    if (keyFor.current?.payload !== payload) keyFor.current = { payload, key: crypto.randomUUID() };

    setSubmitting(true);
    try {
      const res = await createGeneration(req, keyFor.current.key);
      router.push(`/generations/${encodeURIComponent(res.generation_id)}`);
    } catch (err) {
      setErrors([err instanceof ApiError ? err.message : String(err)]);
      setSubmitting(false);
    }
  }

  const selectedProfile = profiles.find((p) => p.id === profileId);

  return (
    <>
      <h1>Make clips from a Twitch VOD</h1>
      <section className="panel">
        <div className="tabs" role="tablist">
          <button type="button" className="tab" role="tab" aria-selected="false" disabled title="Auto-detection arrives in Week 3">
            Generate (coming soon)
          </button>
          <button type="button" className="tab" role="tab" aria-selected="true">
            Clip these timestamps
          </button>
        </div>

        <form onSubmit={submit} noValidate>
          <label htmlFor="source-url">Twitch VOD URL</label>
          <input
            id="source-url"
            type="url"
            inputMode="url"
            autoComplete="off"
            placeholder="https://www.twitch.tv/videos/123456789"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
          />

          <label htmlFor="timestamps">
            Timestamps <span className="hint">one clip per line: start - end, then optional hook text (up to {MAX_INTERVALS} clips, 1–90 s each)</span>
          </label>
          <textarea id="timestamps" placeholder={EXAMPLE} value={times} onChange={(e) => setTimes(e.target.value)} spellCheck={false} />
          {parsed.intervals.length > 0 && (
            <div className="preview" aria-live="polite">
              {parsed.intervals.length} clip{parsed.intervals.length === 1 ? "" : "s"}:{" "}
              {parsed.intervals.map((iv) => `${formatTime(iv.start_ms)}–${formatTime(iv.end_ms)}`).join(", ")}
            </div>
          )}

          <label htmlFor="profile">Streamer layout</label>
          <select id="profile" value={profileId} onChange={(e) => setProfileId(e.target.value)}>
            <option value="">None: use the blurred safe fit</option>
            {profiles.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
                {p.confirmed ? "" : " (layout not confirmed)"}
              </option>
            ))}
          </select>
          <p className="hint profile-links">
            {selectedProfile ? (
              <Link href={`/profiles/${encodeURIComponent(selectedProfile.id)}?from=/`}>Edit {selectedProfile.name}'s layout and rights</Link>
            ) : (
              <Link href="/profiles/new?from=/">Add a streamer</Link>
            )}
          </p>
          {selectedProfile && !selectedProfile.rights_confirmed_at && (
            <p className="notice">Rights are not confirmed on this profile yet, so the API will refuse the request.</p>
          )}
          {selectedProfile && selectedProfile.rights_confirmed_at && !selectedProfile.confirmed && (
            <p className="notice">This layout is not confirmed, so clips will use the safe fit.</p>
          )}

          <label className="check">
            <input type="checkbox" checked={permission} onChange={(e) => setPermission(e.target.checked)} />
            <span>I have permission to clip this VOD. In-stream music may be copyrighted; I will review clips before posting.</span>
          </label>

          {errors.length > 0 && (
            <ul className="errors" role="alert" data-testid="form-errors">
              {errors.map((m) => (
                <li key={m}>{m}</li>
              ))}
            </ul>
          )}

          <div className="actions">
            <button type="submit" className="btn" disabled={submitting}>
              {submitting ? "Starting…" : "Clip these timestamps"}
            </button>
          </div>
        </form>
      </section>

      <h2>Recent generations</h2>
      {recentError && <p className="empty">Could not load recent generations: {recentError}</p>}
      {recent && recent.length === 0 && <p className="empty">Nothing yet. Your generations will show up here.</p>}
      {recent && recent.length > 0 && (
        <ul className="history">
          {recent.map((g) => {
            const s = statusLabel(g.state);
            return (
              <li key={g.id}>
                <Link href={`/generations/${encodeURIComponent(g.id)}`}>
                  <span className="url">{g.source_url ?? g.vod_id}</span>
                  <span className="hint">
                    {g.counts.ready}/{g.counts.selected} clips · {new Date(g.created_at).toLocaleString()}
                  </span>
                  <span className={`badge ${s.tone}`}>{s.label}</span>
                </Link>
              </li>
            );
          })}
        </ul>
      )}
    </>
  );
}
