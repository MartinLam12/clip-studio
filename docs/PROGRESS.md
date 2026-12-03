# Progress log

Unattended runs append one entry per task: what changed, what was checked, and anything uncertain.

## Spec proposals

(none yet)

## 2026-12-03 W1-X1

Section download experiment, done by hand with `scripts/experiments/section_download.py`.

- 3 finished Lacy VODs (2947333708, 2946439768, 2944697080), sections at 1:00:00 and 2:00:00: 6 sections, all within 1 ms of the requested start (0.0, 0.0, 0.3, 0.3, 0.0, 0.0 ms), measured by cross-correlating each section's audio with the full Audio_Only rendition. Gate passed.
- Full Audio_Only download: \~180–250× real time (38–161 s for 2.7–8.3 h VODs), 184–571 MiB.
- 70 s 1080p60 section: 10–14 s to download, 50–65 MiB.
- Start gap: section content begins 0–1.5 s after the requested start (next keyframe). File pts stay VOD-relative, so VOD time = `offset_ms` + pts; seek by timestamp, never by first frame.
- Ingest default is now Audio_Only + video sections with 5 s padding; full download is the fallback (see docs/SPEC.md "Architecture > Section download experiment").
- Results: `data/tmp/experiments/section_download/<vod_id>/results.json` (local only, not committed). Section files there can serve W2-P1's frames.
- Uncertain: assumes the Audio_Only rendition starts at VOD time 0 (its ffprobe start_time is 0.000); not cross-checked against a video rendition. A still-live VOD is refused by the script, since yt-dlp records it at 1× real time.

## 2026-12-03 W1-F1

Fixture script `scripts/make_fixtures.sh [out_dir]` (default `tmp/fixtures/`, gitignored; nothing under data/).

- Four 1920×1080 60 fps H.264 + AAC 48 kHz fixtures, matching Twitch 1080p60 sections so the renderer's 60→30 fps conversion is exercised: `bars.mp4` (10 s, testsrc2 with 4 corner markers and 4 quadrant-centre markers, 8 distinct colours, each unlike the bar under it), `flash_beep.mp4` (15 s, 6-frame white flash + 1 kHz beep at 3.0, 7.5, 12.0 s), `silent.mp4` (30 s, no audio stream), `facecam_layout.mp4` (60 s, 400×300 smptebars "facecam" at the SPEC example face box 1490,760 until 30 s, then at 40,40).
- `fixtures.json` beside them records marker boxes and colours, event times and facecam boxes, for later render tests.
- All files go to `out_dir/.tmp` and are renamed into place only after every file succeeds.
- Tests: `backend/tests/integration/test_make_fixtures.py` (8 tests) runs the script into a pytest temp dir and checks streams, 60 fps, exact frame counts, marker colours (and that each stands out from its surroundings), frame-exact flash edges (frames 180–185 white, 179 and 186 dark), beep onset within 5 ms of the flash, and the facecam move. All 91 backend tests pass; the module adds about 26 s to `uv run pytest`.
- Looked at frames myself (`tmp/frames/fixtures/bars.png`, `flash.png`, `facecam_25s.png`, `facecam_35s.png`). First version had the top-left red marker on testsrc2's red bar, invisible; recoloured and added the "stands out" check.
- Review subagent: fixed its points (markers only in corners missed every real crop, so quadrant-centre markers were added; flash test was not frame-exact; flash end could round to 7 frames; partial publish on failure). Not done: no slow marker on the fixture test; 26 s seemed acceptable.
- Heads-up for W1-R2: this machine's ffmpeg 8.1.2 (Homebrew) is built without libass and freetype, so the `subtitles`/`ass` and `drawtext` filters are missing. Captions and hook via ASS will need an ffmpeg with libass (for example the `ffmpeg-full` formula or a static build); the spec's first-session checklist expects `ffmpeg -filters` to list `subtitles`. W1-R1 (no text) is not affected.

## 2026-12-03 W1-R1

Renderer `backend/app/renderer.py` (+ `probe()` in `backend/app/media.py`).

- Generic layer compositor, built only from typed spec numbers: one `-ss`/`-t` input per segment (`file:` paths, argv only), `fps=30` + `trim=end_frame=N` per segment from the quantized timeline, audio resampled to 48 kHz stereo and padded/trimmed to exactly N×1600 samples (silence via `anullsrc` when the source has no audio), concat, then each layer cropped (even pixels via `geometry.to_pixels`), fitted (cover = scale up + centre crop; contain = scale to fit, centred at even offsets), optionally blurred (fixed: quarter size, `boxblur=10:2`, `eq=brightness=-0.08`) and overlaid on a black 1080×1920 canvas. Audio: `volume` if gain ≠ 0, `loudnorm=I=-14:TP=-1:LRA=11` when normalize and audio exists.
- Seeking by timestamp: ffmpeg's `-ss` counts from the container start time, so `ss = (source_in_ms − offset_ms)/1000 − format_start_s`. A segment before the first video frame or past the video stream's end raises `RenderError` before anything is written ("fetch a wider section").
- Rotated, non-square-SAR, or non-canonical-size sources raise `RenderError` (not supported yet; rotated fixtures are later).
- `render(spec, source_path, work_dir)` writes `video.partial.mp4`, probes it (h264/aac/1080×1920/30 fps/exact frame count, decoded), fsyncs, then renames to `video.mp4` with `command.json` (argv). The caller passes a fresh work_dir and is responsible for asset lookup + SHA-256 (W1-J1/E1). Captions and hook are not drawn yet (W1-R2).
- Tests: `tests/unit/test_renderer.py` (16, graph/argv) and `tests/integration/test_renderer.py` (12): T06 per preset (300 frames, codecs, size, audio length within one AAC frame, clean decode), T07 (top/bottom 100 rows vary, are blurred, strip stays sharp), marker-colour crop mapping for all three presets, a shifted-pts "section" file (video at 1.0 s, audio at 0.978 s, offset_ms 100 000) with flash frames exactly 30–32 and beep within a frame, 2-segment concat (flash at frame 33), silent source gets silent AAC, missing source. Fixture generation moved to a session-scoped `tests/integration/conftest.py`. 119 backend tests pass (~38 s).
- verify-render (on `facecam_layout.mp4` 0–10 s): all three presets h264+aac, 1080×1920, 30 fps, 300 frames. Frames looked at: `tmp/frames/{stacked-facecam,talking-head,safe-fit-blur}/f10.png, f50.png, f90.png` and `sheet.png`. Stacked: smptebars facecam fills 0–730, gameplay 730–1920, no gap row. Talking-head: centred 9:16 crop fills the frame. Safe-fit: sharp 1080×608 strip at y=656 over blurred, darkened fill; no flat bars. testsrc2's burned-in clock reads 1.000/5.000/9.000 s at 10/50/90%. Flash + beep (segment 2–5 s): flash at frame 30 (1.000 s), beep onset 1.000 s, 0 ms apart. Captions/hook checks skipped: not in this task (and this ffmpeg lacks libass, see W1-F1).
- Review subagent: fixed end-of-file check (now video-stream end, not container end), odd overlay offsets (now even), cleanup that could delete an older command.json, missing work_dir fsync; added audio-length, blur and exact `-t` assertions. Not changed: a segment may start up to half a frame before the first video frame (video then lags audio ≤ 16.7 ms, within the one-frame budget).
- Uncertain: `source_gain_db` runs before single-pass loudnorm, so with `normalize: true` it has almost no effect; the spec doesn't say how the two interact. Loudness of the output (−14 LUFS / −1 dBTP) is not measured by any test yet; single-pass loudnorm on short clips may miss the target. Section files from yt-dlp were not rendered (only a simulated shifted-pts file).
