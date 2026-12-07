"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";

import {
  ApiError,
  cancelGeneration,
  fileUrl,
  getClips,
  getGeneration,
  isFinal,
  retryGeneration,
  retryJob,
  type ClipItem,
  type Generation,
} from "@/lib/api";
import { stageLabel, statusLabel } from "@/lib/status";
import { formatTime } from "@/lib/timestamps";

const POLL_MS = 2000;

export default function GalleryPage() {
  const { id } = useParams<{ id: string }>();
  const [gen, setGen] = useState<Generation | null>(null);
  const [clips, setClips] = useState<ClipItem[]>([]);
  const [error, setError] = useState<ApiError | null>(null);
  // Bumped after cancel, retry or regenerate: restarts polling, which stops at a final state.
  const [pollKey, setPollKey] = useState(0);
  const [busy, setBusy] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  async function act(key: string, run: () => Promise<unknown>) {
    setBusy(key);
    setActionError(null);
    try {
      await run();
    } catch (e) {
      setActionError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(null);
      setPollKey((k) => k + 1); // show the new state either way
    }
  }

  function cancel() {
    if (!window.confirm("Stop this generation? Clips that are ready stay ready; the rest are cancelled.")) return;
    act("cancel", () => cancelGeneration(id));
  }

  // Poll both endpoints every 2 s while the generation is active; stop at a
  // final state (docs/SPEC.md "Browser routes").
  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function tick() {
      try {
        // Generation first, clips second: once the generation reads final,
        // the clip list read after it shows every finished export.
        const g = await getGeneration(id);
        const c = await getClips(id);
        if (stopped) return;
        setGen(g);
        setClips(c.clips);
        setError(null);
        if (isFinal(g.state)) return;
      } catch (e) {
        if (stopped) return;
        const err = e instanceof ApiError ? e : new ApiError(0, "error", String(e));
        setError(err);
        if (err.status === 404) return; // unknown id: nothing to wait for
      }
      timer = setTimeout(tick, POLL_MS);
    }
    tick();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [id, pollKey]);

  if (error?.status === 404) {
    return (
      <>
        <h1>Generation not found</h1>
        <p className="empty">
          There is no generation <code>{id}</code>. <Link href="/">Start a new one</Link>.
        </p>
      </>
    );
  }

  const s = gen ? statusLabel(gen.state) : null;
  const done = gen ? gen.counts.ready + gen.counts.failed + clips.filter((c) => c.status === "cancelled").length : 0;
  const total = gen?.counts.selected ?? 0;
  const generationErrors = gen?.errors.filter((e) => !e.clip_id) ?? [];
  // Clips with a playable video: the ones the ZIP holds.
  const readyCount = clips.filter((c) => c.render).length;
  // Hidden while "cancelling": the cancel took, a running job is still stopping.
  const canCancel = gen !== null && !isFinal(gen.state) && gen.stage !== "cancelling";
  // Retry failed or interrupted items only; a cancelled generation is not retried (the API says 409).
  // `retryable` uses the same rules as the endpoint, so the button never leads to `nothing_to_retry`.
  const canRetry = gen !== null && isFinal(gen.state) && gen.state !== "cancelled" && gen.retryable;

  return (
    <>
      <p>
        <Link href="/">← New clips</Link>
      </p>
      <h1>Clips</h1>
      <section className="panel" aria-label="Generation status">
        {!gen && !error && <p className="empty">Loading…</p>}
        {gen && s && (
          <>
            <div className="summary">
              <span className={`badge ${s.tone}`} data-testid="generation-state">
                {s.label}
              </span>
              <span>{isFinal(gen.state) ? `${gen.counts.ready} of ${total} clips ready` : stageLabel(gen.stage)}</span>
              {gen.counts.warning > 0 && <span className="hint">{gen.counts.warning} with warnings</span>}
              {gen.counts.failed > 0 && <span className="hint">{gen.counts.failed} failed</span>}
              {(readyCount > 0 || canCancel || canRetry) && (
                <span className="gen-actions">
                  {canRetry && (
                    <button
                      type="button"
                      className="btn secondary"
                      onClick={() => act("retry", () => retryGeneration(id))}
                      disabled={busy !== null}
                      data-testid="retry-generation"
                      title="Run the failed or interrupted steps again; finished clips are kept"
                    >
                      {busy === "retry" ? "Retrying…" : "Retry failed"}
                    </button>
                  )}
                  {canCancel && (
                    <button
                      type="button"
                      className="btn danger"
                      onClick={cancel}
                      disabled={busy !== null}
                      data-testid="cancel-generation"
                      title="Stop the remaining work; ready clips stay"
                    >
                      {busy === "cancel" ? "Cancelling…" : "Cancel"}
                    </button>
                  )}
                  {readyCount > 0 && (
                    <a
                      className="btn download-all"
                      href={fileUrl(`/generations/${encodeURIComponent(id)}/download-all`)}
                      download
                      data-testid="download-all"
                      title="One ZIP of every ready clip, with a manifest of warnings and clips left out"
                    >
                      Download all ({readyCount})
                    </a>
                  )}
                </span>
              )}
            </div>
            {gen.source_url && <p className="source">{gen.source_url}</p>}
            {!isFinal(gen.state) && total > 0 && (
              <div
                className="progress"
                role="progressbar"
                aria-valuemin={0}
                aria-valuemax={total}
                aria-valuenow={done}
                aria-label="Clips finished"
              >
                <div style={{ width: `${Math.max(4, (100 * done) / total)}%` }} />
              </div>
            )}
            {generationErrors.length > 0 && (
              <ul className="errors">
                {generationErrors.map((e) => (
                  <li key={e.job_id}>
                    {stageLabel(e.stage)} failed: {e.message ?? e.code}
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
        {error && <p className="notice">{error.message} Retrying…</p>}
        {actionError && (
          <p className="notice" role="alert" data-testid="action-error">
            {actionError}
          </p>
        )}
      </section>

      {gen && <LayoutBanner gen={gen} />}

      {gen && clips.length === 0 && (
        <p className="empty" data-testid="no-clips">
          {emptyMessage(gen)}
        </p>
      )}
      {gen?.mode === "auto" && clips.length > 0 && <p className="hint">Ranked best first.</p>}
      <div className="gallery">
        {clips.map((c) => (
          <ClipCard
            key={c.id}
            clip={c}
            generationId={id}
            // A cancelled generation stops polling, so a regenerate there would never show its result.
            onRegenerate={
              c.retry && gen?.state !== "cancelled" ? () => act(`clip:${c.id}`, () => retryJob(c.retry!.job_id)) : undefined
            }
            regenerating={busy === `clip:${c.id}`}
            disabled={busy !== null}
          />
        ))}
      </div>
    </>
  );
}

function emptyMessage(gen: Generation): string {
  if (gen.state === "empty") return "No moment scored above the threshold, so no clips were made. Nothing was padded.";
  if (isFinal(gen.state)) return "No clips were made.";
  if (gen.mode === "auto") return "Finding the best moments. Clips appear here as they finish.";
  return "No clips yet.";
}

/** docs/SPEC.md "Streamer layout setup": prompt a one-time setup when the streamer has no confirmed layout. */
function LayoutBanner({ gen }: { gen: Generation }) {
  if (gen.profile?.confirmed) return null;
  const from = `/generations/${gen.id}`;
  const qs = new URLSearchParams({ vod: gen.vod_id, from }).toString();
  const href = gen.profile ? `/profiles/${encodeURIComponent(gen.profile.id)}?${qs}` : `/profiles/new?${qs}`;
  return (
    <div className="banner" data-testid="layout-banner">
      <span>
        {gen.profile
          ? `${gen.profile.name}'s layout is not confirmed yet, so these clips use the blurred safe fit.`
          : "Set up this streamer's layout once for better clips."}
      </span>
      <Link href={href} className="btn secondary">
        {gen.profile ? "Check the layout" : "Set up layout"}
      </Link>
    </div>
  );
}

function ClipCard({
  clip,
  generationId,
  onRegenerate,
  regenerating,
  disabled,
}: {
  clip: ClipItem;
  generationId: string;
  onRegenerate?: () => void;
  regenerating: boolean;
  disabled: boolean;
}) {
  const s = statusLabel(clip.status);
  const exportReady = clip.export?.status === "ready" && clip.export.url;
  const download = exportReady ? fileUrl(clip.export!.url!) : clip.render ? fileUrl(clip.render.url) : null;
  const warnings = clip.warnings.map((w) => (typeof w === "string" ? w : (w.message ?? w.code)));

  return (
    <article className="clip" data-testid="clip-card" data-status={clip.status}>
      <div className="frame">
        {clip.render ? (
          <video src={fileUrl(clip.render.url)} controls playsInline preload="metadata" />
        ) : (
          <span>{clip.status === "failed" || clip.status === "cancelled" ? "No video" : `${s.label}…`}</span>
        )}
      </div>
      <div className="body">
        <div className="meta">
          <span>
            #{clip.rank} · {formatTime(clip.start_ms)}–{formatTime(clip.end_ms)}
          </span>
          <span className={`badge ${s.tone}`}>{s.label}</span>
        </div>
        {clip.hook_text && <div className="hook">{clip.hook_text}</div>}
        {warnings.length > 0 && (
          <ul className="warnings">
            {warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
        )}
        {clip.error && (
          <ul className="failure">
            <li>
              {stageLabel(clip.error.stage)} failed: {clip.error.message ?? clip.error.code}
            </li>
          </ul>
        )}
        {clip.export?.status === "failed" && (
          <ul className="failure">
            <li>Export failed: Download gives the rendered video without the post text.</li>
          </ul>
        )}
        {(download || clip.revision !== null || onRegenerate) && (
          <div className="downloads">
            {onRegenerate && (
              <button
                type="button"
                className="btn"
                onClick={onRegenerate}
                disabled={disabled}
                data-testid="regenerate"
                title={
                  clip.retry?.stage === "export"
                    ? "Export the post text again; the video is already ready"
                    : "Make this clip again from the same moment; other clips are not touched"
                }
              >
                {regenerating ? "Queuing…" : clip.retry?.stage === "export" ? "Retry export" : "Regenerate"}
              </button>
            )}
            {download && (
              <>
                <a className="btn" href={download} download data-testid="download">
                  Download
                </a>
                {exportReady && (
                  <a className="btn secondary" href={`${fileUrl(clip.export!.url!)}?file=metadata.txt`} download>
                    Post text
                  </a>
                )}
                <Link
                  className="btn secondary"
                  href={`/posts?${new URLSearchParams({ clip: clip.id, generation: generationId })}`}
                  data-testid="log-post"
                >
                  Log post
                </Link>
              </>
            )}
            {clip.revision !== null && (
              <Link className="btn secondary" href={`/clips/${encodeURIComponent(clip.id)}`} data-testid="edit-clip">
                Edit
              </Link>
            )}
          </div>
        )}
      </div>
    </article>
  );
}
