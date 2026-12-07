// Editor edits applied to a ClipSpec (docs/SPEC.md "ClipSpec v1", "Presets").
//
// The editor keeps the revision it started from (`base`) and a small set of
// edits; `applyEdits` turns them into the full spec that POST /clips/{id}/specs
// stores. Edits never mutate `base`, so word edits survive trimming back and
// forth (they are keyed by the word's index in `base`).
//
// * Trim moves the first segment's start and the last segment's end. Caption
//   words are offsets from their segment's start: trimming rebases and clips
//   them, and drops words left with no time (Rules > Captions).
// * The hook is an overlay in output time covering the whole clip, so its end
//   follows the new length (Rules > Overlays).
// * A preset change rebuilds the layers from known face/gameplay boxes and
//   moves captions and hook to the preset's anchors, as the packager does
//   (backend/app/packager.py). No filter text is ever built here.

import type { PresetId } from "./api";
import { formatTime as fmt } from "./timestamps";

export type Rect = { x: number; y: number; w: number; h: number };

export type Segment = { id: string; source_in_ms: number; source_out_ms: number };
export type Layer = { id: string; source_crop: Rect; destination: Rect; fit: "cover" | "contain"; effect: "none" | "blur" };
export type Word = { segment_id: string; start_offset_ms: number; end_offset_ms: number; text: string };
export type Overlay = {
  id: string;
  kind: "hook";
  text: string;
  start_ms: number;
  end_ms: number;
  anchor_x: number;
  anchor_y: number;
  font_size_px: number;
};

export type ClipSpec = {
  schema_version: number;
  clip_id: string;
  revision: number;
  source: {
    vod_id: string;
    asset_id: string;
    sha256: string;
    offset_ms: number;
    duration_ms: number;
    canonical_width: number;
    canonical_height: number;
  };
  preset: { id: PresetId; version: number };
  output: Record<string, unknown>;
  segments: Segment[];
  layers: Layer[];
  captions: { style: Record<string, unknown> & { anchor_y: number }; words: Word[] };
  overlays: Overlay[];
  audio: Record<string, unknown>;
  meta: Record<string, unknown>;
};

/** The clip's layout decision (GET /clips/{id} `layout`): boxes known at packaging time. */
export type LayoutInfo = { preset?: string; face_rect?: Rect | null; game_rect?: Rect | null } | null;

export type Edits = {
  start_ms: number;
  end_ms: number;
  /** Changed caption words by index in the base spec; "" deletes the word. */
  words: Record<number, string>;
  hook: string;
  preset: PresetId;
};

export const FPS = 30;
export const MIN_FRAMES = 1 * FPS;
export const MAX_FRAMES = 90 * FPS;
export const MAX_HOOK_TEXT = 40;
export const MAX_WORD_TEXT = 100;
const HOOK_FONT_PX = 58;
/** Slack outside the file's video frames that the server accepts (backend edits.HALF_FRAME_MS). */
export const HALF_FRAME_MS = 17;
const STACK_SEAM = 0.38;
const FULL: Rect = { x: 0, y: 0, w: 1, h: 1 };

/** preset -> caption and hook anchor_y (docs/SPEC.md "Presets"; packager.ANCHORS). */
export const ANCHORS: Record<PresetId, { caption: number; hook: number }> = {
  "stacked-facecam": { caption: 0.4, hook: 0.07 },
  "talking-head": { caption: 0.7, hook: 0.1 },
  "safe-fit-blur": { caption: 0.7, hook: 0.25 },
};

export const PRESET_LABELS: Record<PresetId, string> = {
  "stacked-facecam": "Stacked facecam",
  "talking-head": "Talking head",
  "safe-fit-blur": "Blurred safe fit",
};

const PRESETS: PresetId[] = ["stacked-facecam", "talking-head", "safe-fit-blur"];

/** Nearest 30 fps frame boundary, rounding half up (backend timeline.ms_to_frame). */
export function msToFrame(ms: number): number {
  return Math.floor((ms * FPS + 500) / 1000);
}

/** Code points, as the API counts text length. */
export function textLength(s: string): number {
  return [...s].length;
}

export function clipRange(spec: ClipSpec): { start_ms: number; end_ms: number } {
  return { start_ms: spec.segments[0].source_in_ms, end_ms: spec.segments[spec.segments.length - 1].source_out_ms };
}

/** VOD-time range of the file's video frames (GET /clips/{id} `video_range`), if probed. */
export type VideoRange = { start_ms: number; end_ms: number } | null;

/**
 * VOD-time trim limits: the pinned file, narrowed to where it has video
 * frames. A section file's video starts 0-1.5 s after its offset (docs/SPEC.md
 * "Seeking"); the server rejects segments outside it (± half a frame).
 */
export function sourceBounds(spec: ClipSpec, video: VideoRange = null): { min_ms: number; max_ms: number } {
  const lo = spec.source.offset_ms;
  const hi = lo + spec.source.duration_ms;
  // Half a frame of slack, as the packager and the server allow (edits.HALF_FRAME_MS).
  return video
    ? { min_ms: Math.max(lo, video.start_ms - HALF_FRAME_MS), max_ms: Math.min(hi, video.end_ms + HALF_FRAME_MS) }
    : { min_ms: lo, max_ms: hi };
}

export function hookText(spec: ClipSpec): string {
  return spec.overlays.find((o) => o.kind === "hook")?.text ?? "";
}

export function initialEdits(spec: ClipSpec): Edits {
  return { ...clipRange(spec), words: {}, hook: hookText(spec), preset: spec.preset.id };
}

/**
 * The boxes `preset` would use, or null if none are known. They come from the
 * spec's own layers when it already uses that preset, else from the clip's
 * layout decision when that decision chose the preset. A stacked layout's
 * small 4:3 facecam box is never stretched into a full-frame talking head:
 * talking-head needs a box made for it (a talking-head profile or the face
 * check's 9:16 crop), as in packaging.
 */
export function presetRects(preset: PresetId, spec: ClipSpec, layout: LayoutInfo): { face: Rect | null; game: Rect | null } | null {
  if (preset === "safe-fit-blur") return { face: null, game: null };
  const layer = (id: string) => spec.layers.find((l) => l.id === id)?.source_crop ?? null;
  if (preset === "stacked-facecam") {
    const own = spec.preset.id === preset ? { face: layer("face"), game: layer("game") } : null;
    if (own?.face && own.game) return own;
    if (layout?.preset === preset && layout.face_rect && layout.game_rect) return { face: layout.face_rect, game: layout.game_rect };
    return null;
  }
  const head = spec.preset.id === preset ? layer("head") : null;
  if (head) return { face: head, game: null };
  if (layout?.preset === preset && layout.face_rect) return { face: layout.face_rect, game: null };
  return null;
}

export type PresetOption = { id: PresetId; label: string; available: boolean; reason: string | null };

const NEEDS: Record<PresetId, string> = {
  "stacked-facecam": "Needs face and gameplay boxes from the streamer's layout setup",
  "talking-head": "Only for a talking-head layout (a talking-head profile, or a clip where the face check found one large face)",
  "safe-fit-blur": "",
};

export function presetOptions(spec: ClipSpec, layout: LayoutInfo): PresetOption[] {
  return PRESETS.map((id) => {
    const available = presetRects(id, spec, layout) !== null;
    return { id, label: PRESET_LABELS[id], available, reason: available ? null : NEEDS[id] };
  });
}

export function layersFor(preset: PresetId, face: Rect | null, game: Rect | null): Layer[] {
  if (preset === "stacked-facecam") {
    if (!face || !game) throw new Error("stacked-facecam needs face and game boxes");
    return [
      { id: "face", source_crop: { ...face }, destination: { x: 0, y: 0, w: 1, h: STACK_SEAM }, fit: "cover", effect: "none" },
      { id: "game", source_crop: { ...game }, destination: { x: 0, y: STACK_SEAM, w: 1, h: 1 - STACK_SEAM }, fit: "cover", effect: "none" },
    ];
  }
  if (preset === "talking-head") {
    if (!face) throw new Error("talking-head needs a face box");
    return [{ id: "head", source_crop: { ...face }, destination: { ...FULL }, fit: "cover", effect: "none" }];
  }
  return [
    { id: "bg", source_crop: { ...FULL }, destination: { ...FULL }, fit: "cover", effect: "blur" },
    { id: "fg", source_crop: { ...FULL }, destination: { ...FULL }, fit: "contain", effect: "none" },
  ];
}

export type WordRow = {
  /** Index in the base spec's words. */
  index: number;
  text: string;
  original: string;
  /** Output time of the word's start in the edited clip. */
  at_ms: number;
};

/** Trimmed segments, or null if the trim leaves the first or last segment empty. */
function trimSegments(base: ClipSpec, edits: Edits): Segment[] | null {
  const segs = base.segments.map((s) => ({ ...s }));
  segs[0].source_in_ms = edits.start_ms;
  segs[segs.length - 1].source_out_ms = edits.end_ms;
  return segs.every((s) => s.source_out_ms > s.source_in_ms) ? segs : null;
}

/** Output length of the trimmed clip in ms, or null if the trim is not valid. */
export function trimmedLength(base: ClipSpec, edits: Edits): number | null {
  if (!Number.isInteger(edits.start_ms) || !Number.isInteger(edits.end_ms)) return null;
  const segs = trimSegments(base, edits);
  return segs ? segs.reduce((a, s) => a + s.source_out_ms - s.source_in_ms, 0) : null;
}

/** Base words placed on the trimmed segments; words with no time left are dropped. */
function placeWords(base: ClipSpec, segs: Segment[]): { index: number; word: Word }[] {
  const byId = new Map(segs.map((s, i) => [s.id, { seg: s, old: base.segments[i] }]));
  const out: { index: number; word: Word }[] = [];
  base.captions.words.forEach((w, index) => {
    const entry = byId.get(w.segment_id);
    if (!entry) return;
    const shift = entry.seg.source_in_ms - entry.old.source_in_ms;
    const len = entry.seg.source_out_ms - entry.seg.source_in_ms;
    const start = Math.max(0, w.start_offset_ms - shift);
    const end = Math.min(len, w.end_offset_ms - shift);
    if (end <= start) return;
    out.push({ index, word: { ...w, start_offset_ms: start, end_offset_ms: end } });
  });
  return out;
}

/** Caption words inside the trimmed clip, with their current text, for the word list. */
export function wordRows(base: ClipSpec, edits: Edits): WordRow[] {
  const segs = trimSegments(base, edits) ?? base.segments;
  const starts = new Map<string, number>();
  let cursor = 0;
  for (const s of segs) {
    starts.set(s.id, cursor);
    cursor += s.source_out_ms - s.source_in_ms;
  }
  return placeWords(base, segs).map(({ index, word }) => ({
    index,
    text: edits.words[index] ?? word.text,
    original: base.captions.words[index].text,
    at_ms: (starts.get(word.segment_id) ?? 0) + word.start_offset_ms,
  }));
}

export type Applied = { spec: ClipSpec; errors: string[] };

/** The spec to save: `base` with the edits applied, and every problem found (empty when it can be saved). */
export function applyEdits(base: ClipSpec, edits: Edits, layout: LayoutInfo, video: VideoRange = null): Applied {
  const errors: string[] = [];
  const spec: ClipSpec = JSON.parse(JSON.stringify(base));
  const { min_ms, max_ms } = sourceBounds(base, video);

  // Trim.
  const okTimes = Number.isInteger(edits.start_ms) && Number.isInteger(edits.end_ms);
  if (!okTimes) errors.push("Start and end must be times like 1:02:03.5");
  else if (edits.start_ms < min_ms) errors.push(`The start can't be before ${fmt(min_ms)} (where this clip's video begins)`);
  else if (edits.end_ms > max_ms) errors.push(`The end can't be after ${fmt(max_ms)} (where this clip's video ends)`);
  // "End after start" only holds for one segment: with several, the first
  // segment's start may lie after the last one's end in source time (segments
  // play in list order, not source order).
  const single = base.segments.length === 1;
  const backwards = okTimes && single && edits.end_ms <= edits.start_ms;
  if (backwards) errors.push("The end must be after the start");
  const segs = okTimes ? trimSegments(base, edits) : null;
  if (okTimes && !backwards && !segs) errors.push("The trim removes a whole segment");
  if (segs) {
    const length = segs.reduce((a, s) => a + s.source_out_ms - s.source_in_ms, 0);
    const frames = msToFrame(length);
    if (frames < MIN_FRAMES || frames > MAX_FRAMES) errors.push(`A clip must be 1 to 90 seconds long (this one is ${length / 1000} s)`);
    // The server's other segment rules (schemas.ClipSpec, timeline.build_timeline):
    // every segment keeps at least one frame on the cumulative 30 fps grid, and no
    // two segments overlap in source time.
    let cum = 0;
    for (const s of segs) {
      const before = msToFrame(cum);
      cum += s.source_out_ms - s.source_in_ms;
      if (msToFrame(cum) <= before) errors.push(`The trim leaves less than one frame of a cut (${s.id})`);
    }
    const bySource = [...segs].sort((a, b) => a.source_in_ms - b.source_in_ms);
    for (let i = 1; i < bySource.length; i++) {
      if (bySource[i].source_in_ms < bySource[i - 1].source_out_ms) errors.push(`The trim makes ${bySource[i].id} overlap ${bySource[i - 1].id}`);
    }
    spec.segments = segs;
  }
  const length = spec.segments.reduce((a, s) => a + s.source_out_ms - s.source_in_ms, 0);

  // Caption words.
  const words: Word[] = [];
  for (const { index, word } of placeWords(base, spec.segments)) {
    const text = index in edits.words ? edits.words[index].trim() : word.text;
    if (!text) continue; // deleted
    if (textLength(text) > MAX_WORD_TEXT) errors.push(`Caption word ${index + 1} is over ${MAX_WORD_TEXT} characters`);
    words.push({ ...word, text });
  }
  spec.captions.words = words;

  // Preset.
  let presetApplied = false;
  if (edits.preset !== base.preset.id) {
    const option = presetOptions(base, layout).find((o) => o.id === edits.preset);
    if (!option?.available) {
      errors.push(`${PRESET_LABELS[edits.preset] ?? edits.preset}: ${option?.reason ?? "unknown preset"}`);
    } else {
      const { face, game } = presetRects(edits.preset, base, layout)!;
      spec.preset = { ...spec.preset, id: edits.preset };
      spec.layers = layersFor(edits.preset, face, game);
      spec.captions.style.anchor_y = ANCHORS[edits.preset].caption;
      presetApplied = true;
    }
  }

  // Hook line: the whole clip, in output time. An untouched hook on an
  // untouched clip stays exactly as stored.
  const hook = edits.hook.trim();
  if (textLength(hook) > MAX_HOOK_TEXT) errors.push(`The hook is ${textLength(hook)} characters; the limit is ${MAX_HOOK_TEXT}`);
  const others = spec.overlays.filter((o) => o.kind !== "hook");
  const old = spec.overlays.find((o) => o.kind === "hook");
  const baseLength = base.segments.reduce((a, s) => a + s.source_out_ms - s.source_in_ms, 0);
  if (!hook) {
    spec.overlays = others;
  } else if (old) {
    const next: Overlay = { ...old, text: hook };
    if (length !== baseLength) Object.assign(next, { start_ms: 0, end_ms: length });
    if (presetApplied) next.anchor_y = ANCHORS[edits.preset].hook;
    // One hook line: a second hook overlay (allowed by the schema, never
    // packaged) is dropped rather than left with a stale end time.
    spec.overlays = spec.overlays.filter((o) => o === old || o.kind !== "hook").map((o) => (o === old ? next : o));
  } else {
    const anchorY = ANCHORS[spec.preset.id].hook;
    spec.overlays = [
      { id: "hook", kind: "hook", text: hook, start_ms: 0, end_ms: length, anchor_x: 0.5, anchor_y: anchorY, font_size_px: HOOK_FONT_PX },
      ...others,
    ];
  }

  return { spec, errors };
}

/** True when the edits would change the spec. */
export function isDirty(base: ClipSpec, edits: Edits, layout: LayoutInfo, video: VideoRange = null): boolean {
  return JSON.stringify(applyEdits(base, edits, layout, video).spec) !== JSON.stringify(base);
}
