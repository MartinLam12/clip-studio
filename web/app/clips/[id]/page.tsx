"use client";

// Optional editor (docs/SPEC.md "Browser routes" /clips/[id]): trim, caption
// words, hook text, preset, and the revision history with revert. Each save
// is a new spec revision (POST /clips/{id}/specs); the old video keeps
// playing until the new render is ready. A stale save (409) keeps every edit
// in the form (T39).

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  ApiError,
  fileUrl,
  getClip,
  getClipRevision,
  retryJob,
  saveClipSpec,
  type ClipDetail,
  type PresetId,
  type RenderInfo,
} from "@/lib/api";
import {
  applyEdits,
  clipRange,
  initialEdits,
  MAX_HOOK_TEXT,
  presetOptions,
  PRESET_LABELS,
  sourceBounds,
  textLength,
  trimmedLength,
  wordRows,
  type ClipSpec,
  type Edits,
  type VideoRange,
} from "@/lib/specEdit";
import { statusLabel } from "@/lib/status";
import { formatTime, parseTime } from "@/lib/timestamps";

const POLL_MS = 2000;
const NUDGE_MS = 500;

type Form = { start: string; end: string; words: Record<number, string>; hook: string; preset: PresetId };

function formFor(spec: ClipSpec): Form {
  const e = initialEdits(spec);
  return { start: formatTime(e.start_ms), end: formatTime(e.end_ms), words: {}, hook: e.hook, preset: e.preset };
}

function editsOf(form: Form): Edits {
  return {
    start_ms: parseTime(form.start) ?? Number.NaN,
    end_ms: parseTime(form.end) ?? Number.NaN,
    words: form.words,
    hook: form.hook,
    preset: form.preset,
  };
}

function busy(r: RenderInfo | null): boolean {
  return r?.status === "pending" || r?.status === "running";
}

export default function ClipEditorPage() {
  const { id } = useParams<{ id: string }>();
  const [detail, setDetail] = useState<ClipDetail | null>(null);
  const [loadError, setLoadError] = useState<ApiError | null>(null);
  // The revision the form started from, and the form itself.
  const [base, setBase] = useState<{ revision: number; spec: ClipSpec } | null>(null);
  const [form, setForm] = useState<Form | null>(null);
  const [errors, setErrors] = useState<string[]>([]);
  // After a 409: the message, and the revision that is current now (null if it could not be read).
  const [stale, setStale] = useState<{ text: string; revision: number | null } | null>(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState<string | null>(null);

  // Requests are numbered: a slow poll that returns after a newer request
  // (e.g. the reload after a save) is dropped instead of rolling the page back.
  const sent = useRef(0);
  const shown = useRef(0);
  const load = useCallback(async (): Promise<ClipDetail | null> => {
    const n = ++sent.current;
    const d = await getClip(id);
    if (n < shown.current) return null;
    shown.current = n;
    setDetail(d);
    setLoadError(null);
    return d;
  }, [id]);

  const startFrom = useCallback((d: ClipDetail) => {
    if (d.spec && d.current_revision !== null) {
      setBase({ revision: d.current_revision, spec: d.spec });
      setForm(formFor(d.spec));
    }
    setErrors([]);
    setStale(null);
  }, []);

  // First load.
  useEffect(() => {
    let stopped = false;
    load()
      .then((d) => !stopped && d && startFrom(d))
      .catch((e) => !stopped && setLoadError(e instanceof ApiError ? e : new ApiError(0, "error", String(e))));
    return () => {
      stopped = true;
    };
  }, [load, startFrom]);

  // Poll while a render of this clip is queued or running, or the clip is not packaged yet.
  const waiting = !!detail && (busy(detail.current_render) || ["queued", "packaging", "rendering"].includes(detail.status));
  useEffect(() => {
    if (!waiting) return;
    const t = setTimeout(() => {
      load()
        .then((d) => {
          // A clip packaged while the page was open: start editing it.
          if (!base && d?.spec) startFrom(d);
        })
        .catch(() => undefined);
    }, POLL_MS);
    return () => clearTimeout(t);
  }, [waiting, detail, load, base, startFrom]);

  const layout = detail?.layout ?? null;
  const video = detail?.video_range ?? null;
  const applied = useMemo(() => (base && form ? applyEdits(base.spec, editsOf(form), layout, video) : null), [base, form, layout, video]);
  // Changed: the spec to save differs from the base. A form edit that cannot
  // apply (e.g. an end before the start) leaves the spec as it was, but still
  // counts, so Save can say what is wrong.
  const specChanged = !!(base && applied && JSON.stringify(applied.spec) !== JSON.stringify(base.spec));
  const formChanged = !!(base && form && JSON.stringify(form) !== JSON.stringify(formFor(base.spec)));
  const dirty = specChanged || (formChanged && !!applied?.errors.length);

  function change(patch: Partial<Form>) {
    setForm((f) => (f ? { ...f, ...patch } : f));
    setErrors([]);
    setSaved(null);
  }

  async function save(baseRevision: number) {
    if (!applied) return;
    if (applied.errors.length) {
      setErrors(applied.errors);
      return;
    }
    setSaving(true);
    let res: Awaited<ReturnType<typeof saveClipSpec>>;
    try {
      res = await saveClipSpec(id, baseRevision, applied.spec);
    } catch (e) {
      const err = e instanceof ApiError ? e : new ApiError(0, "error", String(e));
      if (err.status === 409 && err.code === "stale_revision") {
        // Nothing was stored: keep every edit in the form. Read the current
        // revision directly (load() may drop its answer if a poll is newer).
        load().catch(() => null);
        const cur = await getClip(id)
          .then((d) => d.current_revision)
          .catch(() => null);
        setStale({
          revision: cur,
          text: cur
            ? `Revision ${cur} was saved while you were editing revision ${baseRevision}. Your edits are still here. ` +
              `Saving yours replaces revision ${cur} completely, including anything changed there.`
            : err.message,
        });
      } else {
        setErrors([err.message]);
      }
      setSaving(false);
      return;
    }
    // Stored. Continue from what was saved even if the refresh below fails.
    await afterSave(res.revision, { ...applied.spec, revision: res.revision }, `Saved as revision ${res.revision}.`);
  }

  async function afterSave(revision: number, spec: ClipSpec, message: string) {
    setBase({ revision, spec });
    setForm(formFor(spec));
    setErrors([]);
    setStale(null);
    setSaved(message);
    try {
      // Prefer the stored spec (the server's canonical form) once it is read back.
      const d = await load();
      if (d?.spec && d.current_revision === revision) startFrom(d);
    } catch {
      setSaved(`${message} The page could not refresh; reload it to see the render.`);
    } finally {
      setSaving(false);
    }
  }

  /** Drop the form's edits and start again from whatever revision is current now. */
  async function reloadLatest() {
    try {
      const d = await load();
      if (d) startFrom(d);
    } catch (e) {
      setErrors([e instanceof ApiError ? e.message : String(e)]);
    }
  }

  async function revert(revision: number) {
    if (!detail?.current_revision) return;
    setSaving(true);
    setErrors([]);
    let old: ClipSpec;
    let res: Awaited<ReturnType<typeof saveClipSpec>>;
    try {
      old = (await getClipRevision(id, revision)).spec;
      res = await saveClipSpec(id, detail.current_revision, old);
    } catch (e) {
      setErrors([e instanceof ApiError ? e.message : String(e)]);
      await load().catch(() => null);
      setSaving(false);
      return;
    }
    await afterSave(res.revision, { ...old, revision: res.revision }, `Revision ${revision} copied into revision ${res.revision}.`);
  }

  async function retry(jobId: number) {
    try {
      await retryJob(jobId);
      await load();
    } catch (e) {
      setErrors([e instanceof ApiError ? e.message : String(e)]);
    }
  }

  if (loadError?.status === 404) {
    return (
      <>
        <h1>Clip not found</h1>
        <p className="empty">
          There is no clip <code>{id}</code>. <Link href="/">Start a new generation</Link>.
        </p>
      </>
    );
  }
  if (!detail) {
    return <p className="empty">{loadError ? `${loadError.message}` : "Loading…"}</p>;
  }

  const s = statusLabel(detail.status);
  const gallery = `/generations/${encodeURIComponent(detail.generation_id)}`;

  return (
    <>
      <p>
        <Link href={gallery}>← Back to the clips</Link>
      </p>
      <h1>Edit clip</h1>
      <div className="summary editor-summary">
        <span className={`badge ${s.tone}`} data-testid="clip-status">
          {s.label}
        </span>
        {detail.current_revision !== null && <span data-testid="current-revision">Revision {detail.current_revision}</span>}
        {detail.spec && <span className="hint">{PRESET_LABELS[detail.spec.preset.id]}</span>}
      </div>

      <div className="editor">
        <div className="editor-side">
          <Player detail={detail} onRetry={retry} />
        </div>

        <div className="editor-main">
          {!base || !form || !applied ? (
            <section className="panel">
              <p className="empty">This clip has no spec yet ({s.label.toLowerCase()}). Editing opens once it is laid out.</p>
            </section>
          ) : (
            <form
              className="panel editor-form"
              aria-label="Edit clip"
              noValidate
              onSubmit={(e) => {
                e.preventDefault();
                save(base.revision);
              }}
            >
              {/* Locked while saving: the form is reset from the saved spec afterwards, which would drop anything typed meanwhile. */}
              <fieldset className="bare" disabled={saving} data-testid="edit-fields">
                <TrimFields base={base.spec} video={video} form={form} onChange={change} />
                <HookField form={form} onChange={change} />
                <PresetField base={base.spec} layout={layout} form={form} onChange={change} />
                <WordsField base={base.spec} form={form} onChange={change} />
              </fieldset>

              {stale && (
                <div className="errors stale" role="alert" data-testid="stale">
                  <p>{stale.text}</p>
                  {stale.revision !== null && (
                    <div className="actions">
                      <button type="button" className="btn" disabled={saving} onClick={() => save(stale.revision!)}>
                        Save mine as revision {stale.revision + 1}
                      </button>
                      <button type="button" className="btn secondary" disabled={saving} onClick={() => reloadLatest()}>
                        Load revision {stale.revision} (drop my edits)
                      </button>
                    </div>
                  )}
                </div>
              )}
              {errors.length > 0 && (
                <ul className="errors" role="alert" data-testid="form-errors">
                  {errors.map((m) => (
                    <li key={m}>{m}</li>
                  ))}
                </ul>
              )}
              <div className="actions">
                <button type="submit" className="btn" disabled={saving || !dirty || !!stale} data-testid="save">
                  {saving ? "Saving…" : `Save as revision ${base.revision + 1}`}
                </button>
                <button type="button" className="btn secondary" disabled={saving || !dirty} onClick={() => startFrom(detail)}>
                  Discard changes
                </button>
                {!dirty && !saved && <span className="hint">No changes yet.</span>}
                {saved && (
                  <span className="saved-inline" role="status" data-testid="saved">
                    {saved}
                  </span>
                )}
              </div>
            </form>
          )}

          <History detail={detail} dirty={dirty} busy={saving} onRevert={revert} />
        </div>
      </div>
    </>
  );
}

function Player({ detail, onRetry }: { detail: ClipDetail; onRetry: (jobId: number) => void }) {
  const ready = detail.ready_render;
  const cur = detail.current_render;
  const newer = cur && ready && cur.id !== ready.id ? cur : null;
  const failed = cur && (cur.status === "failed" || cur.status === "cancelled") ? cur : null;
  return (
    <section className="panel player" aria-label="Video">
      <div className="frame">
        {ready?.url ? (
          <video key={ready.id} src={fileUrl(ready.url)} controls playsInline preload="metadata" data-testid="player" />
        ) : (
          <span>{failed ? "No video" : "No video yet"}</span>
        )}
      </div>
      <div className="player-notes" data-testid="render-state">
        {ready && <p className="hint">Showing revision {ready.spec_revision}.</p>}
        {busy(cur) && (
          <p className="notice" data-testid="rendering">
            Rendering revision {cur!.spec_revision}…{ready ? ` Revision ${ready.spec_revision} plays until it is ready.` : ""}
          </p>
        )}
        {failed && (newer || !ready) && (
          <div className="errors" data-testid="render-failed">
            <p>
              Revision {failed.spec_revision} failed to render: {failed.error?.message ?? failed.error?.code ?? failed.status}
              {ready ? `. Revision ${ready.spec_revision} is still the video.` : ""}
            </p>
            {failed.job_id !== null && failed.status === "failed" && (
              <button type="button" className="btn secondary" onClick={() => onRetry(failed.job_id!)}>
                Retry render
              </button>
            )}
          </div>
        )}
      </div>
    </section>
  );
}

type FieldProps = { form: Form; onChange: (patch: Partial<Form>) => void };

function TrimFields({ base, video, form, onChange }: FieldProps & { base: ClipSpec; video: VideoRange }) {
  const { min_ms, max_ms } = sourceBounds(base, video);
  const orig = clipRange(base);
  const start = parseTime(form.start);
  const end = parseTime(form.end);
  const length = trimmedLength(base, editsOf(form));
  const nudge = (key: "start" | "end", ms: number | null, by: number) => {
    if (ms === null) return;
    onChange({ [key]: formatTime(Math.min(max_ms, Math.max(min_ms, ms + by))) });
  };
  return (
    <fieldset className="field-group">
      <legend>Trim</legend>
      <p className="hint">
        Times in the VOD. The video for this clip covers {formatTime(min_ms)}–{formatTime(max_ms)}; it was cut at {formatTime(orig.start_ms)}–
        {formatTime(orig.end_ms)}. Extended parts have no captions.
      </p>
      <div className="trim">
        {(["start", "end"] as const).map((key) => {
          const ms = key === "start" ? start : end;
          return (
            <div key={key} className="trim-field">
              <label htmlFor={`trim-${key}`}>{key === "start" ? "Start" : "End"}</label>
              <div className="trim-row">
                <button type="button" className="btn secondary nudge" aria-label={`${key} 0.5 s earlier`} onClick={() => nudge(key, ms, -NUDGE_MS)}>
                  −0.5 s
                </button>
                <input id={`trim-${key}`} type="text" inputMode="decimal" value={form[key]} onChange={(e) => onChange({ [key]: e.target.value })} />
                <button type="button" className="btn secondary nudge" aria-label={`${key} 0.5 s later`} onClick={() => nudge(key, ms, NUDGE_MS)}>
                  +0.5 s
                </button>
              </div>
            </div>
          );
        })}
      </div>
      <p className="hint" data-testid="trim-length">
        {length !== null ? `Length ${(length / 1000).toFixed(1)} s` : "Enter a start and an end"}
      </p>
    </fieldset>
  );
}

function HookField({ form, onChange }: FieldProps) {
  const n = textLength(form.hook.trim());
  return (
    <fieldset className="field-group">
      <legend>Hook line</legend>
      <label htmlFor="hook" className="sr-only">
        Hook line
      </label>
      <input id="hook" type="text" value={form.hook} placeholder="No hook" onChange={(e) => onChange({ hook: e.target.value })} />
      <p className={`hint ${n > MAX_HOOK_TEXT ? "over" : ""}`}>
        {n}/{MAX_HOOK_TEXT} characters · shown at the top for the whole clip · leave empty for none
      </p>
    </fieldset>
  );
}

function PresetField({ base, layout, form, onChange }: FieldProps & { base: ClipSpec; layout: ClipDetail["layout"] }) {
  const options = presetOptions(base, layout);
  return (
    <fieldset className="field-group">
      <legend>Layout preset</legend>
      <div className="presets" role="radiogroup" aria-label="Layout preset">
        {options.map((o) => (
          <label key={o.id} className={`preset-option ${o.available ? "" : "off"}`}>
            <input type="radio" name="preset" value={o.id} checked={form.preset === o.id} disabled={!o.available} onChange={() => onChange({ preset: o.id })} />
            <span>
              {o.label}
              {o.reason && <span className="hint"> · {o.reason}</span>}
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function WordsField({ base, form, onChange }: FieldProps & { base: ClipSpec }) {
  const rows = wordRows(base, editsOf(form));
  return (
    <fieldset className="field-group">
      <legend>Caption words</legend>
      {rows.length === 0 ? (
        <p className="hint">No caption words in this clip.</p>
      ) : (
        <>
          <p className="hint">Fix a misheard word in place. Clear a word to remove it. Times are from the start of the clip.</p>
          <ol className="words" data-testid="words">
            {rows.map((r) => (
              <li key={r.index} className={r.text !== r.original ? "changed" : ""}>
                <label htmlFor={`word-${r.index}`} className="word-time">
                  {formatTime(r.at_ms)}
                </label>
                <input
                  id={`word-${r.index}`}
                  type="text"
                  value={r.text}
                  aria-label={`Caption word ${r.index + 1} at ${formatTime(r.at_ms)}`}
                  onChange={(e) => {
                    const words = { ...form.words };
                    if (e.target.value === r.original) delete words[r.index];
                    else words[r.index] = e.target.value;
                    onChange({ words });
                  }}
                />
              </li>
            ))}
          </ol>
        </>
      )}
    </fieldset>
  );
}

function History({ detail, dirty, busy, onRevert }: { detail: ClipDetail; dirty: boolean; busy: boolean; onRevert: (r: number) => void }) {
  if (detail.revisions.length === 0) return null;
  const readyRev = detail.ready_render?.spec_revision;
  return (
    <section className="panel" aria-label="Revision history">
      <h2 className="panel-title">Revisions</h2>
      {dirty && <p className="hint">Save or discard your edits to revert.</p>}
      <ol className="revisions" data-testid="revisions">
        {detail.revisions.map((r) => {
          const s = r.summary;
          const current = r.revision === detail.current_revision;
          return (
            <li key={r.revision} className="revision" data-testid="revision" data-revision={r.revision}>
              <div className="revision-text">
                <div className="revision-main">
                  <strong>Revision {r.revision}</strong>
                  {current && <span className="badge ok">current</span>}
                  {r.revision === readyRev && <span className="badge">playing</span>}
                  <span className="hint">{new Date(r.created_at).toLocaleString()}</span>
                </div>
                <div className="hint">
                  {s.preset ? PRESET_LABELS[s.preset] : "?"}
                  {s.start_ms !== null && s.end_ms !== null && ` · ${formatTime(s.start_ms)}–${formatTime(s.end_ms)}`}
                  {` · ${(s.length_ms / 1000).toFixed(1)} s · ${s.words} ${s.words === 1 ? "word" : "words"}`}
                  {s.hook_text ? ` · “${s.hook_text}”` : " · no hook"}
                </div>
              </div>
              {!current && (
                <button type="button" className="btn secondary" disabled={dirty || busy} onClick={() => onRevert(r.revision)}>
                  Revert to this
                </button>
              )}
            </li>
          );
        })}
      </ol>
    </section>
  );
}
