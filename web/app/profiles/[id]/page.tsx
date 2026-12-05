"use client";

// Streamer layout setup (docs/SPEC.md "Streamer layout setup"): three frames
// from the VOD, drag a face box and a gameplay box, saved normalized to the
// source size. Skipping keeps the blurred safe fit.
//
// /profiles/new?vod=<id>&from=<path> creates a profile; /profiles/<id> edits
// one (frames from ?vod=, else the profile's newest VOD with video).

import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";

import { BOX_LABEL, BoxEditor, type BoxKind } from "@/components/BoxEditor";
import { LayoutPreview } from "@/components/LayoutPreview";
import {
  ApiError,
  createProfile,
  getFrames,
  getProfile,
  patchProfile,
  type Frame,
  type PresetId,
  type Profile,
  type ProfileFields,
} from "@/lib/api";
import { safeReturn } from "@/lib/nav";
import { fromPixels, toApiRect, toPixels, type Rect } from "@/lib/rects";
import { formatTime } from "@/lib/timestamps";

const PRESETS: { id: PresetId; label: string; needs: BoxKind[]; hint: string }[] = [
  { id: "stacked-facecam", label: "Stacked facecam", needs: ["face", "game"], hint: "Face on top, gameplay below." },
  { id: "talking-head", label: "Talking head", needs: ["face"], hint: "One face crop fills the frame." },
  { id: "safe-fit-blur", label: "Blurred safe fit", needs: [], hint: "The whole frame as a strip over a blurred fill." },
];

/** VOD time of a frame, to the second. */
const frameTime = (ms: number) => formatTime(Math.round(ms / 1000) * 1000);

export default function ProfileSetupPage() {
  return (
    <Suspense fallback={<p className="empty">Loading…</p>}>
      <ProfileSetup />
    </Suspense>
  );
}

function ProfileSetup() {
  const { id } = useParams<{ id: string }>();
  const search = useSearchParams();
  const router = useRouter();
  const isNew = id === "new";
  const backTo = safeReturn(search.get("from"));
  const vodParam = search.get("vod");

  const [profile, setProfile] = useState<Profile | null>(null);
  const [loadError, setLoadError] = useState<ApiError | null>(null);
  const [frames, setFrames] = useState<Frame[] | null>(null);
  const [framesError, setFramesError] = useState<string | null>(null);
  const [current, setCurrent] = useState(0);

  const [name, setName] = useState("");
  const [preset, setPreset] = useState<PresetId>("stacked-facecam");
  const [boxes, setBoxes] = useState<Record<BoxKind, Rect | null>>({ face: null, game: null });
  const [active, setActive] = useState<BoxKind>("face");
  const [credit, setCredit] = useState("");
  const [notes, setNotes] = useState("");
  const [rights, setRights] = useState(false);

  const [errors, setErrors] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);

  // Load the profile (unless new), then the frames.
  useEffect(() => {
    let stop = false;
    async function load() {
      let vodId = vodParam;
      if (!isNew) {
        try {
          const p = await getProfile(id);
          if (stop) return;
          setProfile(p);
          setName(p.name);
          setPreset(p.default_preset ?? (p.face_rect && p.game_rect ? "stacked-facecam" : p.face_rect ? "talking-head" : "stacked-facecam"));
          setBoxes({ face: p.face_rect, game: p.game_rect });
          setCredit(p.credit);
          setNotes(p.campaign_notes);
          setRights(p.rights_confirmed_at !== null);
          vodId ??= p.frames_vod_id;
        } catch (e) {
          if (!stop) setLoadError(e instanceof ApiError ? e : new ApiError(0, "error", String(e)));
          return;
        }
      }
      if (!vodId) {
        setFrames([]);
        return;
      }
      try {
        const res = await getFrames(vodId);
        if (!stop) setFrames(res.frames);
      } catch (e) {
        if (!stop) {
          setFramesError(e instanceof ApiError ? e.message : String(e));
          setFrames([]);
        }
      }
    }
    load();
    return () => {
      stop = true;
    };
  }, [id, isNew, vodParam]);

  const source = frames && frames.length > 0 ? { width: frames[0].width, height: frames[0].height } : null;
  const sizesDiffer = !!frames && frames.some((f) => Math.abs(f.width / f.height - frames[0].width / frames[0].height) > 0.01);
  const savedGeometryDiffers =
    !!source &&
    !!profile?.source_width &&
    !!profile.source_height &&
    Math.abs(profile.source_width / profile.source_height - source.width / source.height) > 0.01;
  const presetInfo = PRESETS.find((p) => p.id === preset)!;
  const missing = presetInfo.needs.filter((k) => !boxes[k]);

  const setBox = (kind: BoxKind, rect: Rect | null) => {
    setBoxes((b) => ({ ...b, [kind]: rect }));
    setSaved(false);
  };

  async function save(e: React.FormEvent) {
    e.preventDefault();
    const problems: string[] = [];
    if (!name.trim()) problems.push("Give the streamer a name");
    const editingLayout = !!source;
    if (editingLayout) for (const k of missing) problems.push(`${presetInfo.label} needs a ${BOX_LABEL[k].toLowerCase()} box`);
    setErrors(problems);
    if (problems.length) return;

    const fields: ProfileFields = {
      name: name.trim(),
      credit: credit.trim(),
      campaign_notes: notes,
      rights_confirmed: rights,
    };
    if (editingLayout) {
      Object.assign(fields, {
        face_rect: boxes.face ? toApiRect(boxes.face) : null,
        game_rect: boxes.game ? toApiRect(boxes.game) : null,
        source_width: source.width,
        source_height: source.height,
        default_preset: preset,
        confirmed: true,
      });
    }
    setSaving(true);
    try {
      if (isNew) {
        const p = await createProfile({ ...fields, name: fields.name!, ...(vodParam ? { vod_id: vodParam } : {}) });
        const qs = new URLSearchParams();
        if (vodParam) qs.set("vod", vodParam);
        if (search.get("from")) qs.set("from", backTo);
        qs.set("saved", "1");
        router.replace(`/profiles/${encodeURIComponent(p.id)}?${qs}`);
        return;
      }
      const p = await patchProfile(id, fields);
      setProfile(p);
      setSaved(true);
    } catch (err) {
      setErrors([err instanceof ApiError ? err.message : String(err)]);
    } finally {
      setSaving(false);
    }
  }

  useEffect(() => {
    if (search.get("saved") === "1") setSaved(true);
  }, [search]);

  // Messages describe the form as it was submitted; editing clears them.
  useEffect(() => setErrors([]), [name, boxes, preset]);

  if (loadError?.status === 404) {
    return (
      <>
        <h1>Profile not found</h1>
        <p className="empty">
          There is no streamer profile <code>{id}</code>. <Link href="/">Back home</Link>.
        </p>
      </>
    );
  }

  return (
    <>
      <p>
        <Link href={backTo}>← Back</Link>
      </p>
      <h1>{isNew ? "Set up a streamer layout" : `Layout: ${profile?.name ?? "…"}`}</h1>
      <p className="lede">
        Drag a <b className="tag face">face</b> box and a <b className="tag game">gameplay</b> box on the frame. The same boxes are used
        for every clip of this streamer, so check them on all three frames. Skipping keeps the blurred safe fit.
      </p>
      {loadError && <p className="notice">{loadError.message}</p>}

      <form onSubmit={save} noValidate>
        <section className="panel setup">
          {frames === null && !loadError && <p className="empty">Loading frames…</p>}
          {frames !== null && frames.length === 0 && (
            <p className="notice" data-testid="no-frames">
              {framesError ?? "No video has been fetched for this streamer yet."} Make clips from one of their VODs (with this profile
              selected), then come back to draw the boxes. You can still save the name, credit and rights below.
            </p>
          )}
          {frames && frames.length > 0 && (
            <div className="setup-grid">
              <div className="setup-main">
                <div className="tool-row" role="radiogroup" aria-label="Box to draw">
                  {(["face", "game"] as BoxKind[]).map((k) => (
                    <button
                      key={k}
                      type="button"
                      role="radio"
                      aria-checked={active === k}
                      className={`tool ${k}${active === k ? " on" : ""}`}
                      onClick={() => setActive(k)}
                    >
                      {boxes[k] ? `Adjust ${BOX_LABEL[k].toLowerCase()} box` : `Draw ${BOX_LABEL[k].toLowerCase()} box`}
                    </button>
                  ))}
                  {boxes[active] && (
                    <button type="button" className="tool clear" onClick={() => setBox(active, null)}>
                      Clear {BOX_LABEL[active].toLowerCase()}
                    </button>
                  )}
                </div>
                <BoxEditor
                  src={frames[current].image}
                  alt={`Frame at ${frameTime(frames[current].t_ms)}`}
                  boxes={boxes}
                  active={active}
                  editable
                  onChange={setBox}
                  onActivate={setActive}
                />
                <div className="thumbs" aria-label="Frames">
                  {frames.map((f, i) => (
                    <button
                      key={`${f.t_ms}-${i}`}
                      type="button"
                      className={`thumb${i === current ? " on" : ""}`}
                      onClick={() => setCurrent(i)}
                      aria-pressed={i === current}
                      aria-label={`Show frame ${i + 1} at ${frameTime(f.t_ms)}`}
                    >
                      <BoxEditor src={f.image} alt="" boxes={boxes} active={active} />
                      <span>{frameTime(f.t_ms)}</span>
                    </button>
                  ))}
                </div>
                {sizesDiffer && <p className="notice">These frames do not all have the same shape; the boxes may not fit every part of the VOD.</p>}
                {savedGeometryDiffers && (
                  <p className="notice">
                    The saved boxes were drawn on {profile!.source_width}×{profile!.source_height} video; these frames are{" "}
                    {source!.width}×{source!.height}. Check the boxes before saving.
                  </p>
                )}
                <Numbers boxes={boxes} width={source!.width} height={source!.height} onChange={setBox} />
              </div>

              <aside className="setup-side">
                <div>
                  <label htmlFor="preset">Clip layout</label>
                  <select id="preset" value={preset} onChange={(e) => (setPreset(e.target.value as PresetId), setSaved(false))}>
                    {PRESETS.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.label}
                      </option>
                    ))}
                  </select>
                  <p className="hint">{presetInfo.hint}</p>
                  <p className="hint">Rough preview of frame {current + 1}, without captions or hook.</p>
                </div>
                <div className="preview-box">
                  {missing.length === 0 ? (
                    <LayoutPreview src={frames[current].image} preset={preset} face={boxes.face} game={boxes.game} />
                  ) : (
                    <div className="preview-missing">
                      Draw the {missing.map((k) => BOX_LABEL[k].toLowerCase()).join(" and ")} box{missing.length > 1 ? "es" : ""} to see a preview
                    </div>
                  )}
                </div>
              </aside>
            </div>
          )}
        </section>

        <section className="panel details">
          <label htmlFor="profile-name">Streamer name</label>
          <input id="profile-name" type="text" value={name} maxLength={100} onChange={(e) => setName(e.target.value)} />

          <label htmlFor="credit">
            Credit <span className="hint">added to each clip's post text</span>
          </label>
          <input id="credit" type="text" value={credit} maxLength={200} onChange={(e) => setCredit(e.target.value)} />

          <label htmlFor="campaign-notes">
            Campaign rules <span className="hint">tags, length limits, where to post</span>
          </label>
          <textarea id="campaign-notes" className="plain" value={notes} maxLength={5000} onChange={(e) => setNotes(e.target.value)} />

          <label className="check">
            <input type="checkbox" checked={rights} onChange={(e) => setRights(e.target.checked)} />
            <span>I have this streamer's permission to clip their VODs. Credit alone is not permission.</span>
          </label>

          {errors.length > 0 && (
            <ul className="errors" role="alert" data-testid="form-errors">
              {errors.map((m) => (
                <li key={m}>{m}</li>
              ))}
            </ul>
          )}
          {saved && (
            <p className="saved" role="status" data-testid="saved">
              Saved. {profile?.confirmed ? `New clips for ${profile.name} use the ${PRESETS.find((p) => p.id === profile.default_preset)?.label.toLowerCase() ?? "saved"} layout.` : ""}{" "}
              Clips already made keep their layout.
            </p>
          )}

          <div className="actions">
            <button type="submit" className="btn" disabled={saving || frames === null}>
              {saving ? "Saving…" : frames === null ? "Loading…" : source ? "Save and use this layout" : "Save details"}
            </button>
            <Link href={backTo} className="btn secondary" data-testid="skip">
              {isNew ? "Skip: use the safe fit" : "Back without saving"}
            </Link>
          </div>
        </section>
      </form>
    </>
  );
}

/** Exact box positions in source pixels, for keyboard users and fine-tuning. */
function Numbers({
  boxes,
  width,
  height,
  onChange,
}: {
  boxes: Record<BoxKind, Rect | null>;
  width: number;
  height: number;
  onChange: (kind: BoxKind, rect: Rect) => void;
}) {
  return (
    <details className="numbers">
      <summary>Exact numbers (pixels of the {width}×{height} source)</summary>
      {(["face", "game"] as BoxKind[]).map((kind) => (
        <NumberRow key={kind} kind={kind} rect={boxes[kind]} width={width} height={height} onChange={onChange} />
      ))}
    </details>
  );
}

function NumberRow({
  kind,
  rect,
  width,
  height,
  onChange,
}: {
  kind: BoxKind;
  rect: Rect | null;
  width: number;
  height: number;
  onChange: (kind: BoxKind, rect: Rect) => void;
}) {
  const px = useMemo(() => (rect ? toPixels(rect, width, height) : null), [rect, width, height]);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [bad, setBad] = useState(false);
  useEffect(() => {
    setDraft(px ? { x: String(px.x), y: String(px.y), w: String(px.w), h: String(px.h) } : { x: "", y: "", w: "", h: "" });
    setBad(false);
  }, [px]);

  function commit(next: Record<string, string>) {
    setDraft(next);
    const r = fromPixels({ x: Number(next.x), y: Number(next.y), w: Number(next.w), h: Number(next.h) }, width, height);
    const blank = Object.values(next).some((v) => v.trim() === "");
    setBad(!r && !blank);
    if (r && !blank) onChange(kind, r);
  }

  return (
    <fieldset className={`num-row${bad ? " bad" : ""}`}>
      <legend>{BOX_LABEL[kind]}</legend>
      {(["x", "y", "w", "h"] as const).map((k) => (
        <label key={k}>
          {k}
          <input
            type="number"
            inputMode="numeric"
            min={0}
            value={draft[k] ?? ""}
            aria-label={`${BOX_LABEL[kind]} ${k}`}
            onChange={(e) => commit({ ...draft, [k]: e.target.value })}
          />
        </label>
      ))}
      {bad && <span className="hint">Outside the frame</span>}
    </fieldset>
  );
}
