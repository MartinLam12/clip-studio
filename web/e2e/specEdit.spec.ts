// Unit tests for the editor's spec edits (no browser needed).
import { expect, test } from "@playwright/test";

import { applyEdits, initialEdits, isDirty, presetOptions, presetRects, sourceBounds, wordRows, type ClipSpec, type Edits } from "../lib/specEdit";

const FACE = { x: 0.776, y: 0.704, w: 0.208, h: 0.278 };
const GAME = { x: 0.245, y: 0, w: 0.51, h: 1 };

/** Stacked clip of source 10.000–16.000 s (file 0–60 s), a word every 400 ms, hook over the whole clip. */
function base(): ClipSpec {
  const words = Array.from({ length: 15 }, (_, i) => ({ segment_id: "seg_01", start_offset_ms: i * 400, end_offset_ms: i * 400 + 300, text: `w${i}` }));
  return {
    schema_version: 1,
    clip_id: "clp_1",
    revision: 3,
    source: { vod_id: "vod_1", asset_id: "ast_1", sha256: "a".repeat(64), offset_ms: 0, duration_ms: 60_000, canonical_width: 1920, canonical_height: 1080 },
    preset: { id: "stacked-facecam", version: 1 },
    output: { width: 1080, height: 1920, fps: 30, video_codec: "h264", audio_codec: "aac", target_lufs: -14 },
    segments: [{ id: "seg_01", source_in_ms: 10_000, source_out_ms: 16_000 }],
    layers: [
      { id: "face", source_crop: FACE, destination: { x: 0, y: 0, w: 1, h: 0.38 }, fit: "cover", effect: "none" },
      { id: "game", source_crop: GAME, destination: { x: 0, y: 0.38, w: 1, h: 0.62 }, fit: "cover", effect: "none" },
    ],
    captions: { style: { font_asset_id: "font_1", anchor_y: 0.4 }, words },
    overlays: [{ id: "hook", kind: "hook", text: "He did NOT see that", start_ms: 0, end_ms: 6_000, anchor_x: 0.5, anchor_y: 0.07, font_size_px: 58 }],
    audio: { source_gain_db: 0, normalize: true },
    meta: { title: "", description: "", hashtags: [], credit: "" },
  };
}

const edit = (spec: ClipSpec, change: Partial<Edits>): Edits => ({ ...initialEdits(spec), ...change });

test("no edits give the base spec back unchanged", () => {
  const b = base();
  const before = JSON.stringify(b);
  const out = applyEdits(b, initialEdits(b), null);
  expect(out.errors).toEqual([]);
  expect(out.spec).toEqual(b);
  expect(isDirty(b, initialEdits(b), null)).toBe(false);
  expect(JSON.stringify(b)).toBe(before); // base never mutated
});

test("trimming the start rebases words, clips a straddling word and drops cut ones", () => {
  const b = base();
  const out = applyEdits(b, edit(b, { start_ms: 11_100 }), null);
  expect(out.errors).toEqual([]);
  expect(out.spec.segments).toEqual([{ id: "seg_01", source_in_ms: 11_100, source_out_ms: 16_000 }]);
  const w = out.spec.captions.words;
  // w0-w1 end before 1100 ms; w2 (800-1100) ends exactly at the cut and is dropped; w3 (1200-1500) -> 100-400.
  expect(w[0]).toEqual({ segment_id: "seg_01", start_offset_ms: 100, end_offset_ms: 400, text: "w3" });
  expect(w).toHaveLength(12);
  expect(out.spec.overlays[0]).toMatchObject({ start_ms: 0, end_ms: 4_900, text: "He did NOT see that" });
  expect(isDirty(b, edit(b, { start_ms: 11_100 }), null)).toBe(true);

  // A word straddling the cut is clipped to start at 0.
  const straddle = applyEdits(b, edit(b, { start_ms: 11_300 }), null).spec.captions.words[0];
  expect(straddle).toEqual({ segment_id: "seg_01", start_offset_ms: 0, end_offset_ms: 200, text: "w3" });
});

test("trimming the end drops and clips words past it", () => {
  const b = base();
  const out = applyEdits(b, edit(b, { end_ms: 11_500 }), null);
  expect(out.errors).toEqual([]);
  const w = out.spec.captions.words;
  expect(w.map((x) => x.text)).toEqual(["w0", "w1", "w2", "w3"]);
  expect(w[3]).toMatchObject({ start_offset_ms: 1200, end_offset_ms: 1500 });
  const clipped = applyEdits(b, edit(b, { end_ms: 11_350 }), null).spec.captions.words;
  expect(clipped[3]).toMatchObject({ start_offset_ms: 1200, end_offset_ms: 1350 });
  expect(out.spec.overlays[0].end_ms).toBe(1_500);
});

test("extending the start shifts words later; the new part has no captions", () => {
  const b = base();
  const out = applyEdits(b, edit(b, { start_ms: 8_000 }), null);
  expect(out.errors).toEqual([]);
  expect(out.spec.captions.words[0]).toMatchObject({ start_offset_ms: 2_000, end_offset_ms: 2_300, text: "w0" });
  expect(out.spec.overlays[0].end_ms).toBe(8_000);
});

test("trim limits: source file, order, 1-90 s in frames", () => {
  const b = base();
  const errs = (c: Partial<Edits>) => applyEdits(b, edit(b, c), null).errors.join(" | ");
  expect(errs({ start_ms: -1 })).toContain("can't be before 0:00");
  expect(errs({ end_ms: 60_001 })).toContain("can't be after 1:00");
  expect(errs({ end_ms: 10_000 })).toContain("end must be after the start");
  expect(errs({ start_ms: Number.NaN })).toContain("times like");
  expect(errs({ end_ms: 10_983 })).toContain("1 to 90 seconds"); // 983 ms = 29.49 frames -> 29
  expect(errs({ end_ms: 10_984 })).toBe(""); // 29.52 -> 30 frames
  const long = base();
  long.source.duration_ms = 200_000;
  expect(applyEdits(long, edit(long, { end_ms: 100_016 }), null).errors).toEqual([]); // 90.016 s rounds to 2700 frames
  expect(applyEdits(long, edit(long, { end_ms: 100_017 }), null).errors.join()).toContain("1 to 90 seconds");
});

test("word edits are kept by index across trims; empty deletes; long text is an error", () => {
  const b = base();
  const e = edit(b, { words: { 3: "  WAIT ", 4: "" } });
  let out = applyEdits(b, e, null);
  expect(out.spec.captions.words.map((w) => w.text).slice(2, 5)).toEqual(["w2", "WAIT", "w5"]);
  expect(out.spec.captions.words).toHaveLength(14);

  // Trim past word 3, then back: the edit is still there.
  expect(wordRows(b, { ...e, start_ms: 11_600 }).map((r) => r.index)[0]).toBe(4);
  out = applyEdits(b, { ...e, start_ms: 10_000 }, null);
  expect(out.spec.captions.words[3].text).toBe("WAIT");

  const rows = wordRows(b, edit(b, { start_ms: 11_100, words: { 3: "WAIT" } }));
  expect(rows[0]).toEqual({ index: 3, text: "WAIT", original: "w3", at_ms: 100 });

  expect(applyEdits(b, edit(b, { words: { 0: "x".repeat(101) } }), null).errors.join()).toContain("Caption word 1 is over 100");
});

test("hook: edit, clear, add, and the 40 code point limit", () => {
  const b = base();
  expect(applyEdits(b, edit(b, { hook: "  New hook " }), null).spec.overlays).toEqual([{ ...b.overlays[0], text: "New hook" }]);
  expect(applyEdits(b, edit(b, { hook: "   " }), null).spec.overlays).toEqual([]);

  const none = base();
  none.overlays = [];
  none.preset = { id: "safe-fit-blur", version: 1 };
  const added = applyEdits(none, edit(none, { hook: "Added" }), null).spec.overlays;
  expect(added).toEqual([{ id: "hook", kind: "hook", text: "Added", start_ms: 0, end_ms: 6_000, anchor_x: 0.5, anchor_y: 0.25, font_size_px: 58 }]);

  expect(applyEdits(b, edit(b, { hook: "😀".repeat(40) }), null).errors).toEqual([]);
  expect(applyEdits(b, edit(b, { hook: "x".repeat(41) }), null).errors.join()).toContain("41 characters");
});

test("preset changes rebuild layers and move captions and hook", () => {
  const b = base();
  const safe = applyEdits(b, edit(b, { preset: "safe-fit-blur" }), null);
  expect(safe.errors).toEqual([]);
  expect(safe.spec.preset).toEqual({ id: "safe-fit-blur", version: 1 });
  expect(safe.spec.layers.map((l) => [l.id, l.fit, l.effect])).toEqual([["bg", "cover", "blur"], ["fg", "contain", "none"]]);
  expect(safe.spec.captions.style.anchor_y).toBe(0.7);
  expect(safe.spec.overlays[0].anchor_y).toBe(0.25);

  // A stacked layout's small 4:3 facecam box is not stretched into a full-frame talking head.
  expect(presetOptions(b, { preset: "stacked-facecam", face_rect: FACE, game_rect: GAME }).map((o) => o.available)).toEqual([true, false, true]);
  expect(applyEdits(b, edit(b, { preset: "talking-head" }), null).errors.join()).toContain("Only for a talking-head layout");

  // From safe fit there are no boxes unless the layout decision chose that preset.
  const s = safe.spec;
  expect(presetOptions(s, null).map((o) => o.available)).toEqual([false, false, true]);
  expect(presetOptions(s, { preset: "safe-fit-blur", face_rect: FACE, game_rect: GAME }).map((o) => o.available)).toEqual([false, false, true]);
  expect(applyEdits(s, edit(s, { preset: "stacked-facecam" }), null).errors.join()).toContain("Needs face and gameplay boxes");
  const layout = { preset: "stacked-facecam", face_rect: FACE, game_rect: GAME };
  expect(presetRects("stacked-facecam", s, layout)).toEqual({ face: FACE, game: GAME });
  const back = applyEdits(s, edit(s, { preset: "stacked-facecam" }), layout);
  expect(back.errors).toEqual([]);
  expect(back.spec.layers).toEqual(b.layers);
  expect(back.spec.captions.style.anchor_y).toBe(0.4);
  expect(back.spec.overlays[0].anchor_y).toBe(0.07);

  // Talking head: from a talking-head decision (face check crop), and back from a talking-head spec.
  const crop = { x: 0.3, y: 0, w: 0.316, h: 1 };
  const head = applyEdits(s, edit(s, { preset: "talking-head" }), { preset: "talking-head", face_rect: crop });
  expect(head.errors).toEqual([]);
  expect(head.spec.layers).toEqual([{ id: "head", source_crop: crop, destination: { x: 0, y: 0, w: 1, h: 1 }, fit: "cover", effect: "none" }]);
  expect(head.spec.captions.style.anchor_y).toBe(0.7);
  expect(head.spec.overlays[0].anchor_y).toBe(0.1);
  expect(presetOptions(head.spec, null).map((o) => o.available)).toEqual([false, true, true]);
});

test("trim limits follow the file's video frames when known", () => {
  const b = base();
  b.source.offset_ms = 5_000; // a section file starting at 5 s whose video starts 1.2 s in
  const video = { start_ms: 6_200, end_ms: 40_000 };
  // Half a frame (17 ms) of slack either side, as the server allows.
  expect(sourceBounds(b, video)).toEqual({ min_ms: 6_183, max_ms: 40_017 });
  expect(sourceBounds(b, null)).toEqual({ min_ms: 5_000, max_ms: 65_000 });
  expect(applyEdits(b, edit(b, { start_ms: 6_000 }), null, video).errors.join()).toContain("can't be before 0:06.183");
  expect(applyEdits(b, edit(b, { start_ms: 6_182 }), null, video).errors.join()).toContain("can't be before");
  expect(applyEdits(b, edit(b, { start_ms: 6_183 }), null, video).errors).toEqual([]);
  expect(applyEdits(b, edit(b, { end_ms: 40_017 }), null, video).errors).toEqual([]);
  expect(applyEdits(b, edit(b, { end_ms: 40_018 }), null, video).errors.join()).toContain("can't be after 0:40.017");
});

test("a clip packaged a few ms outside the video range still saves a hook-only edit", () => {
  // The packager accepts a clip up to half a frame before the first video frame.
  const b = base();
  b.segments[0].source_in_ms = 9_990;
  const video = { start_ms: 10_000, end_ms: 15_995 };
  const out = applyEdits(b, edit(b, { hook: "new hook" }), null, video);
  expect(out.errors).toEqual([]);
  expect(out.spec.segments[0]).toEqual({ id: "seg_01", source_in_ms: 9_990, source_out_ms: 16_000 });
});

test("multi-segment trims: a zero-frame segment or an overlap is refused before saving", () => {
  const b = base();
  b.segments = [
    { id: "seg_01", source_in_ms: 10_000, source_out_ms: 15_000 },
    { id: "seg_02", source_in_ms: 20_000, source_out_ms: 25_000 },
  ];
  b.captions.words = [];
  b.overlays = [];
  expect(applyEdits(b, edit(b, {}), null).errors).toEqual([]);
  // 10 ms left of seg_01 rounds to zero frames on the 30 fps grid.
  expect(applyEdits(b, edit(b, { start_ms: 14_990 }), null).errors.join()).toContain("less than one frame of a cut (seg_01)");
  expect(applyEdits(b, edit(b, { start_ms: 14_960 }), null).errors).toEqual([]); // 40 ms = 1 frame
  // Segments out of source order: moving the first segment's start earlier runs into the second.
  const rev = base();
  rev.segments = [
    { id: "seg_01", source_in_ms: 20_000, source_out_ms: 25_000 },
    { id: "seg_02", source_in_ms: 10_000, source_out_ms: 15_000 },
  ];
  rev.captions.words = [];
  rev.overlays = [];
  // The first start (20 s) lies after the last end (15 s): still a valid clip, and editable.
  expect(applyEdits(rev, edit(rev, { hook: "ok" }), null).errors).toEqual([]);
  expect(applyEdits(rev, edit(rev, { start_ms: 21_000 }), null).errors).toEqual([]);
  expect(applyEdits(rev, edit(rev, { start_ms: 14_000 }), null).errors.join()).toContain("seg_01 overlap");
  expect(applyEdits(rev, edit(rev, { start_ms: 25_000 }), null).errors.join()).toContain("removes a whole segment");
});

test("a second hook overlay is dropped, not left with a stale end", () => {
  const b = base();
  b.overlays.push({ ...b.overlays[0], id: "hook2", text: "second" });
  const out = applyEdits(b, edit(b, { end_ms: 12_000 }), null);
  expect(out.spec.overlays).toEqual([{ ...b.overlays[0], end_ms: 2_000 }]);
});
