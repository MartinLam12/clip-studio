# Progress log

Unattended runs append one entry per task: what changed, what was checked, and anything uncertain.

## Spec proposals

- (W1-J1) "Data model > assets" lists kinds audio, chat, words, signals, source, section, font, but `renders.asset_id` must point at an asset for the rendered MP4. Proposal: add kind `render`. Built that way for now.
- (W1-E1) "State transitions" gives exports pending → running → ready / failed / cancelled, but `exports.render_id` is unique, so a retry has to reuse the row: built as failed/cancelled/interrupted → pending on retry (an interrupted export job leaves the export `failed`). Proposal: add "failed / cancelled → pending on retry" to the export row of the table.
- (W1-R2) T08 says emoji are "shown literally", but libass cannot draw colour emoji: with the pinned font they render as a missing-glyph box, and glyphs missing from the pinned font fall back to system fonts (machine-dependent). Nothing is injected either way. Proposal: T08 expects "no injection; emoji may show as a box", or the packager strips emoji from caption and hook text, or the spec pins a fallback font with emoji/CJK coverage. Built as "box" for now.
- (W1-R2) "ClipSpec v1 > Assets" pins the font by ID + SHA-256 but no task says where the font comes from, and nothing may be downloaded. Built with `app/fonts.install_font` plus the macOS system Arial Bold (`/System/Library/Fonts/Supplemental/Arial Bold.ttf`) as the default in the gate script and tests. Proposal: name the v1 caption font in the spec (and how it is installed into `library/fonts/`).
- (W1-J1) `clips.ready_render_id` and `renders.clip_id` reference each other. SQLite cannot add the second foreign key later with ALTER TABLE, so `ready_render_id` has no FK; code only sets it to a ready render of the same clip. Proposal: say so in the spec, or drop the column and derive it.
- (W2-I1) T15 needs "chat marked unavailable", but the data model has nowhere to record it: `vods` has no metadata column, and an asset row needs a file. Built as `chat: {available, reason, ...}` inside the audio asset's `metadata_json`, read with `ingest_stage.chat_status()`. Proposal: add `vods.metadata_json` (or a `chat_state` column), or bless the audio-asset field.
- (W2-M1) Nothing links a VOD or generation to a streamer profile: `vods.profile_id` exists, but no step sets it. Built as `overrides.profile_id` on POST /generations (rights must be confirmed on that profile, else 409). It is stored in `settings_json` and copied to `vods.profile_id` if that is empty. Proposal: name this field in the API table, or match the profile from the VOD's channel name at ingest.
- (W2-M1) "Generation outcomes" says a generation is `completed` once every clip has a valid video. But the gallery stops polling at a final state, so a clip whose export is still running would never get its download link. Built so a generation stays `running` while any of its exports is pending or running. Proposal: add that to the outcomes text.
- (W2-M1) The "Folder layout" shows `derived/{input_hash}/words.json`. A transcript with failed windows must not be reused, but it still needs a file, so the file is `derived/{input_hash}/words_{asset_id}.json`. Only a complete transcript (no failed windows) is reused. Proposal: allow the asset ID in the file name.
- (W2-I1) The spec says "chat download" but names no source. yt-dlp 2026.11.23 has no Twitch chat support. Built with a pluggable `ChatSource`, and the default is Twitch's public web GraphQL endpoint (`VideoCommentsByOffsetOrCursor`, using yt-dlp's default public client ID; no account, no key). It is unofficial and may be blocked. Proposal: name the chat source in the spec.
- (W2-U2) The API table has no field for the setup page to find a VOD's frames from a profile, or to link a VOD set up from the gallery banner. Built as additive fields: `frames_vod_id` on profile responses (newest linked VOD with fetched video), optional `vod_id` on POST /profiles (links that VOD if it has no profile), and `profile {id, name, confirmed}` on GET /generations/{id}. Proposal: list them in "API and routes".
- (W3-S2) "Fusion fix" says to z-score the fused series per availability group "if T25 fails on real VODs". T25 itself is synthetic, and with correlated peaks (the realistic case the spec names) the bare √(Σw²) rule fails it: the missing-chat half gets about 20% of picks against a planted 50%. Built with the per-group z-score on by default (`rank(..., group_zscore=True)`; `False` gives the bare rule for W3-EVAL). Also added a rule the spec doesn't have: a group under 60 bins (5 min) keeps its sqrt-rule value unless it is the largest group, so the 3-bin chat-lag tail on every VOD isn't z-scored over 3 values. Proposal: state that the fallback is the default and give the minimum group size.
- (W2-U2) The posts table gives no platform list or URL rule. Built with free-text platform (1–40 chars; the page suggests TikTok, YouTube Shorts, Instagram Reels, X, Facebook Reels), http(s) URLs without credentials, and 409 for the same URL twice on one clip. Proposal: fix a platform list if views are to be compared per platform.
- (W3-S3) "Refine" says to move each edge to the *nearest* boundary and also to keep 20–60 s by default. The two can conflict: the nearest start boundary may leave a 19 s clip. Built so the 20–60 s default wins, then more edges on a boundary, then the smaller move. Edges with no boundary in reach may also move freely (up to ±15 s) just far enough to reach 20 s. Near the VOD edges a candidate is only 15–30 s long, so without this rule it would stay short. Proposal: state the priority, and say whether lengthening without a boundary is allowed.
- (W3-F1) "Cache keys" says a weight change runs "ASR only for new windows". Windows are merged (±60 s around each candidate), and the cache key is the merged window. So a new candidate whose window overlaps a cached one changes the merged window, and that whole stretch is transcribed again. Proposal: say whether "new windows" means merged windows (as built) or new audio (which would need sub-window reuse or unmerged fixed-grid windows).
- (W3-F1) The `candidates(vod_id, analysis_revision)` index suggests candidates are shared per VOD and revision. But weights and threshold are per generation, so each auto generation writes its own candidate rows (IDs derived from generation + moment). Unselected candidates get `rejection_reason = "not_selected"`. Proposal: say whether candidates are per generation, or bump `analysis_revision` when the analysis settings change.
- (W4-X1) The outro rule with the task's phrase list does not demote clips 5 or 8 on VOD 2949545691: neither clip says any listed phrase (see the 2026-12-07 W4-X1 entry). Proposal, to decide by you, since it is fitted to one VOD: add "about to get off", "wrap this up", "very tired", "i'm exhausted" (and maybe "raiding"). With those added, a replay demotes 5 and 8 past the cap and keeps 1, 2, 4. You can try it now without a code change via `CLIPSTUDIO_SIGNOFF_PHRASES`. Also open: whether "transcript window" should mean the clip's own words (as built) or each candidate's own ±60 s window, and whether a demoted clip may fall past the cap of 12 (as built) or must always be kept.
- (W4-X2) "Moment scoring > Bin" says "Chat: messages per bin" and does not mention the bot/command filter that is now built. Proposal: add "excluding bot accounts (`CLIPSTUDIO_CHAT_BOTS`) and messages starting with "!"" to that row. Also open: Twitch alert texts with no bot sender (Hype Train, "gifted", "subscribed": 169 on VOD 2949545691) are not filtered. They may come from a bot account, which only a fresh chat download (now with senders) can show.
- (W4-X3) "Moment scoring > Select" says the second deduplication reruns the IoU rule and does not mention the near-duplicate rule that is now built. Proposal: add "and drops a clip that overlaps a higher-ranked selected clip by more than 5 s (`CLIPSTUDIO_MAX_OVERLAP_S`; empty turns it off), tuned on one VOD (2949545691)". Note that with clips of 10 s or more, IoU ≥ 0.5 always means more than 5 s of overlap, so at the default the IoU rule no longer changes any result.
- (W4-L1) "Layout decision" row 2 says "No profile". Built literally: the face check runs only when the generation has no profile. A draft (unconfirmed) profile, or one whose geometry doesn't match, still goes straight to safe fit without a face check. Proposal: say whether an unusable profile should fall through to the face check. Also, "large" and "safe bounds" have no numbers in the spec. Built as face height ≥ 15 % of the frame, confidence ≥ 0.5, exactly one such face per counted frame, and a fixed 9:16 crop that keeps every counted face 5 % of the crop size away from its edges. Proposal: record these as starting values next to the 80 %. Note that a face hidden for a moment (hands over the face, looking down) counts as a miss: on a real 16 s Just Chatting window, 2 of 8 frames were like that, so the clip got safe fit (see the W4-L1 entry).
- (W4-T1) "Audio" says "Trim at most 1 s of silence per edge when no speech or action is cut" but gives no numbers. Built as: silence means 20 ms frames at or under -50 dBFS RMS on the source (`CLIPSTUDIO_TRIM_SILENCE_DB`). A 200 ms guard is kept before sound and words. Trims under 100 ms are dropped, and a clip is never trimmed below 10 s. Only edges inside a transcribed ASR window are trimmed. `CLIPSTUDIO_EDGE_TRIM=0` turns the trim off. "Action" is read as sound only; visual action is not checked. Proposal: record these numbers in "Audio". Also open: the clips API, gallery and post tracker still show the selected interval (`start_ms`/`end_ms`), not the trimmed one. The `end_clamped` case already behaves this way. Proposal: say which one the API should show.
- (W4-A1) "Audio" says "Normalize to −14 LUFS, true peak −1 dBTP" but not how, nor what happens to near-silence. Built as: audio-only EBU R128 passes find a gain (refined until within 0.2 LU), then the render applies the gain plus a 4× oversampled lookahead limiter at −2.5 dBFS. That margin keeps the AAC-encoded file at ≤ −1 dBTP. Audio at or under −70 LUFS (the R128 absolute gate, judged before source gain) gets no gain. There is no cap on the gain, so −65 LUFS room tone gets about +51 dB. A clip that still misses ±1 LU after 5 passes is published, with `on_target: false` in `command.json`. Proposal: record the method in "Audio", and decide (a) whether to cap the gain for near-silent clips and (b) whether an off-target clip should get a warning in the UI.
- (W5-E1) "State transitions" says a clip goes "ready → queued on edit". Packaging already set `rendering` when it queues a render, and the edit uses the same code, so an edited clip is `rendering` until its render ends. When that render fails, the clip goes back to `ready`/`needs_attention`, keeping its old video. Proposal: say "ready → rendering on edit", or decide that `queued` is wanted. Also open: (a) The API table gives `POST /jobs/{id}/retry` no response shape; built as `{job_id, retry_of}`, and only render and export jobs are accepted (others get 409 `retry_unsupported` until the generation retry exists). (b) An edit is allowed on a clip of a cancelled generation; the generation keeps showing `cancelled` while the edit renders. (c) The edit may only point at a ready source or section asset of the clip's own VOD, with matching SHA-256, and at a ready font when it draws text (422 otherwise). The spec doesn't say this.
- (W5-E2) (a) "Section download experiment" says an edit that extends past the padded section triggers a re-fetch of the wider range. Not built: the task doesn't list it, and it needs a new ingest stage and a new pinned asset. For now the editor stops a trim at the file's video frames (± half a frame), and the server answers 422 `outside_video`. Proposal: make it its own task, or say editor trims stay inside the downloaded section in v1. (b) This settles the W4-T1 open point for the gallery: `GET /generations/{id}/clips` `start_ms`/`end_ms` are now the current spec's range (first segment in, last segment out), so trims, whether from the editor or packaging's edge-silence trim, show on the card. The selection keeps the picked interval. The post tracker still shows the selection. (c) "Browser routes" lists crop for the editor; the W5-E2 task doesn't, so crop editing is not built.
- (W6-S1) "API and routes" lists only 422/404/409, and has no route for the CSRF token. Built with: `GET /session` (sets the HttpOnly SameSite=Strict `clipstudio_session` cookie, returns `{csrf_token}`), 400 `bad_host`, 403 `bad_origin` / `csrf_missing` / `csrf_invalid`, 415 `json_only`. "Check Origin" is read as: an exact allowlist (`CLIPSTUDIO_ALLOWED_ORIGINS`), plus refusing `Sec-Fetch-Site: cross-site` (a cross-site `<img>` sends no Origin). "Per-session" is read as: the token is bound to the browser's session cookie and to a per-process secret, so tokens die on API restart (the web client fetches a new one and retries once). Proposal: list the route and these codes in "API and routes".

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

## 2026-12-03 W1-R2 skipped: tagged [needs-human]

This machine's ffmpeg (8.1.2, Homebrew) has no libass or freetype: `ffmpeg -filters` lists neither `subtitles`/`ass` nor `drawtext` (also noted under W1-F1). W1-R2 must burn ASS captions and pass verify-render, which needs that filter. Installing another ffmpeg would download something no task names, so I tagged the task with the fix (`brew install ffmpeg-full` or any build where `ffmpeg -filters` lists `subtitles`) and took W1-J1. Nothing was tried three times; this is an environment prerequisite, not a code problem.

## 2026-12-03 W1-J1

Database, migration, job queue and worker. New: `app/models.py`, `app/db.py`, `app/jobs.py`, `app/worker.py`, `app/proc.py`, `app/render_stage.py`, `migrations/` (Alembic, revision 0001). Dependencies added: sqlmodel 0.0.50 (SQLAlchemy 2.1), alembic 1.20. README updated.

- Tables: all 12 from "Data model", with the listed unique keys and indexes. Times are integer ms since the epoch; JSON columns are TEXT; entity IDs are prefixed strings, job IDs integers. The migration seeds the three presets (version 1, recipe from "Layout and visual style > Presets"). A test checks that the migration and the models agree (alembic `compare_metadata` is empty).
- Every connection: WAL, `foreign_keys=ON`, `busy_timeout=5000`, `synchronous=NORMAL`. SQLite here is 3.45.3 (≥ 3.35 for `RETURNING`).
- Queue (`app/jobs.py`): the spec's claim query (tie-break on `id` added). `succeed` applies the stage's artifact rows, marks the job succeeded and inserts next jobs in one transaction; duplicate `run_key` is skipped. A retry is a new row, `attempt + 1`, `run_key` `<base>#retry<n>`. Transient errors retry automatically at most twice (30 s, then 120 s). A finished job never changes status again. Manual retry is allowed for failed or interrupted jobs only. `add_spec_revision` validates the ClipSpec before writing anything; the server assigns `revision`. It then writes the spec row, a pending render and its job in one transaction.
- Worker (`python -m app.worker`):
  - Takes a `flock` on `data/worker.lock`; a second worker exits with code 1.
  - Migrates the database on start.
  - Startup recovery: stops the process group a dead worker left. That happens only for `running` jobs, and only if the group leader's `ps lstart` still matches the one recorded in `tmp/{job_id}/pgid`. Then it marks `running` jobs interrupted, together with their render rows (failed) and clips. It deletes `tmp/<digits>/` folders; other folders under tmp/ are left alone. It also deletes `media/*/clips/*/*/rnd_*` folders that have no ready render row.
  - Loop: claim → heartbeat thread (10 s, runs during subprocess waits) → stage → record. The loop catches its own errors and backs off.
  - Cancel: a pending job is cancelled at once. For a running job, the flag is read on the next heartbeat and the process group gets TERM, then KILL after 5 s. Cancel is also checked just before publish; once the folder has been renamed into place, the publish wins.
- Render stage: checks the source asset (kind source/section, state ready, SHA-256 equals the spec's pin, size equals the row, path stays inside data/). It renders into `tmp/{job_id}/render/`, writes `manifest.json` (fsynced), renames the folder to `media/{vod}/clips/{clip}/{rev}/{render_id}/` and fsyncs the parent. Then one commit stores the render asset row, sets the render to ready and sets the clip's `ready_render_id`, but only if the render's revision is still current.
- Renderer change: ffmpeg now runs through `app.proc.run`, in its own process group, with cancel and timeout. `command.json` is fsynced. The output and filter graph are unchanged.
- Tests (163 pass, about 45 s):
  - `tests/unit/test_db.py` (5): migration matches the models, pragmas, presets, FK enforcement.
  - `tests/unit/test_jobs.py` (27):
    - T10: a real two-connection race on one job, plus 4 claimers on 20 jobs with no job shared.
    - Claim order and due time; success and rollback atomicity; a success is never overwritten.
    - Retry schedule: 30 s, then 120 s, then stop.
    - Cancel; render retry rows.
    - T03 no-job check: 7 invalid specs leave no job, spec or render row.
  - `tests/unit/test_worker.py` (16):
    - T11: a running job is marked interrupted on restart and its temp folder is deleted; the retry succeeds and the old row stays interrupted.
    - Lock, both in-process and as a second process.
    - Heartbeat moves during subprocess waits.
    - Cancel kills a grandchild process.
    - Recorded groups: a group whose ID was reused, or whose job is not running, is never signalled.
    - Unrecorded render folders are removed.
    - The loop survives a DB error.
  - `tests/integration/test_worker_render.py` (2), T12: a real `python -m app.worker` process is SIGKILLed while ffmpeg writes `video.partial.mp4`. Afterwards there is no `video.mp4` under media/, no render asset and no ready row; ffmpeg outlives the worker. The restart stops that group, and the retry renders 900 frames into the right folder with a matching SHA-256 and manifest. A second test: a SHA-256 mismatch fails as `asset_mismatch` and publishes nothing. The worker and jobs tests were run 5 times in a row with no flakes.
- Not run: verify-render. The renderer's output is unchanged, and the render tests plus T12 probe real output. No UI changes, so no screenshots.
- Review subagent: fixed all six points:
  - cancel after ffmpeg could still publish;
  - startup could signal a reused process-group ID;
  - one DB error stopped the loop;
  - published folders without a row were never cleaned up;
  - manifest and command files were not fsynced;
  - retry accepted cancelled jobs, and render rows for automatic retries were created too late, which could leave a clip stuck in `rendering`.

  Also added an inverted-segment T03 case.
- Uncertain:
  - The source is checked by size, not re-hashed, before each render (hashing a 10 GB source on every render seemed too slow). The pin is still checked against the asset row's SHA-256.
  - `ps lstart` has 1 s resolution, so a process-group ID reused within the same second would still be signalled.
  - If recording a result fails (DB busy for more than 5 s), the job stays `running` until the next worker start marks it interrupted.
  - The cancel-just-before-publish path has no test of its own.
  - Generation states are not derived yet; that is W3-F1.

## 2026-12-03 W1-E1

Export: a ready render becomes `data/outbox/{export_id}/` with `clip.mp4`, `metadata.txt` and `manifest.json`. New: `app/export.py`, `app/files.py` (hash, fsync and path helpers, moved out of `render_stage.py`, which still re-exports them). Changed: `render_stage.py`, `jobs.py`, `worker.py`, `media.py`.

- **Trigger.** When a final render becomes the clip's ready render, the same commit adds the export row (pending) and an `export` job (`run_key export:{render_id}`). A render of an older revision is not exported.
- **`request_export(session, render_id)`.** Creates at most one export per render (unique `render_id`; a concurrent insert falls back to the existing row).
  - A ready, pending or running export is returned unchanged, with no new job: repeat export returns the same export.
  - A failed or cancelled export keeps its row and ID and gets a new job attempt.
  - A render that is not ready, or is a preview, is refused (`ExportStateError`) and nothing is written.
- **Export stage.**
  - Checks the render is ready, its asset is a ready `render` asset, and the file size matches the row.
  - Copies the file into `tmp/{job_id}/export/` and re-hashes the copy against the asset's SHA-256.
  - Probes and decodes it: codec, 1080×1920, 30 fps, and a decoded frame count equal to the render manifest's.
  - Writes `metadata.txt` (title, credit, hashtags, description) and `manifest.json` with the export, render, clip, generation and VOD IDs, the pinned spec revision and content hash, the preset, the source pin, credit, title, description, hashtags, clip warnings, and each file's SHA-256 and size.
  - Fsyncs, checks cancel one last time, renames into `outbox/` and fsyncs the parent. The export is then committed ready together with the job's success.
- **Publish wins.** If an earlier attempt published the folder but its commit failed (for example, the DB was busy), the retry takes over that folder once its manifest IDs and file hashes check out. Anything else at that path is removed and rebuilt.
- **Other changes.**
  - Worker startup removes `outbox/exp_*` folders that have no ready export row.
  - The export row follows its job: failed, cancelled and interrupted jobs mark it `failed` or `cancelled`, and a retry sets it back to `pending`.
  - An ffprobe timeout is now `ProbeTimeout` (a `ProbeError` subclass); export treats it as transient.
- **Tests.** 173 backend tests pass, about 50 s. `tests/integration/test_export.py` has 10 tests:
  - T13: manifest revision, credit, and SHA-256 equal to the outbox file and the render asset; probe of the outbox clip (60 frames); exact `metadata.txt`; a repeat request returns the same ID with no new row, job or folder, and the files are untouched.
  - Failures: a corrupted render (same size) fails with `export_mismatch` and publishes nothing; a manual retry reuses the export ID. A frame-count mismatch fails the decode check (`export_invalid`).
  - Revisions: only the current revision is exported.
  - Cancel: a pending job is cancelled, then requeued by a repeat request. Cancel while running publishes nothing.
  - Crash and commit failure: a crash after publish is cleaned up on restart, and the retry then succeeds. A published folder whose commit failed is adopted by the retry, with the files unchanged.
  - Refusals: a render that is not ready, and an unknown render.
  - Empty meta.
- **Not run.** verify-render: the renderer's output is unchanged, and the tests probe the exported clip. No UI changes, so no screenshots.
- **Review subagent.** Fixed:
  - A published folder whose commit failed made every retry fail with `export_exists`; the retry now adopts it.
  - Failed or cancelled exports could not be redone; a repeat request now requeues them.
  - A probe timeout was a permanent error.
  - Tests did not reach the decode check or cancel while running.

  Not changed:
  - Copy, fsync and disk errors stay non-transient. The spec says disk-full waits for you, and an `OSError` doesn't reliably tell a temporary error from disk-full.
  - "Interrupted" maps to `failed` on the export row, because the spec has no interrupted export state.
  - A ready export whose folder was deleted by hand still reads `ready`. Startup reconciliation of missing files is a wider "mark assets whose file is missing" job that nothing does yet, for renders either.
- **Uncertain.**
  - The export's ffprobe decode check runs via `subprocess.run` rather than the job's process group, so cancel cannot stop it mid-probe. It is bounded by the probe timeout.
  - The `IntegrityError` path for two concurrent `request_export` calls has no test.
  - Nothing is added for the "gallery entry" yet. The clip's `ready_render_id` is still set at render time, and the gallery is W2-U1.
  - The outbox clip is a full copy, so disk use is doubled per clip. A hardlink would save space but ties the outbox file to the render's inode.

## 2026-12-04 setup
- ffmpeg-full (with libass, so the `ass` and `subtitles` filters are available) is now first on PATH via `~/.zshrc` (`/opt/homebrew/opt/ffmpeg-full/bin`).
- The old Homebrew ffmpeg crashed on a missing libx265 after the x265 upgrade. It was repaired by `brew upgrade ffmpeg` (8.1.2 -> 9.1), and `/opt/homebrew/bin/ffmpeg -version` now starts.
- Backend tests with ffmpeg-full first on PATH: 175 passed.
- W1-R2 unblocked (removed `[needs-human]`).

## 2026-12-04 W1-R2
Captions and the hook line, drawn by one ASS compiler with libass.

- **Compiler (`app/captions.py`).**
  - Caption words are upper-cased and grouped 1–3 per line (`max_words`). A line never spans a cut or a pause over 700 ms.
  - Each word has its own event showing the whole line with that word in `highlight_color`. The event lasts until the next word of the line starts, so the highlight stays on a word through a short pause inside its line.
  - Times go through the frame-quantized timeline, and event boundaries sit halfway between frames. ffmpeg hands libass truncated ms, so a boundary placed exactly on a frame (for example frame 111 = 3700 ms, reported as 3699) would switch one frame late.
  - A word shorter than one frame keeps a frame and stays in its line.
  - The hook is a bold, top-centred line on a 75 % opaque black box (`BorderStyle 3`), at the overlay's anchor and size. It runs for the overlay's output-time interval.
- **Escaping.** Every piece of spec text is escaped the same way:
  - A backslash becomes backslash + U+2060.
  - `{` and `}` become `\{` and `\}`.
  - CR, LF, U+2028/2029 and control characters become spaces.
  - I checked by rendering that libass draws all of these literally.
- **Renderer.**
  - When a spec has words or overlays, the renderer writes `captions.ass` into the work dir and appends `ass=filename=captions.ass:fontsdir=fonts` as the last video filter.
  - ffmpeg runs with the work dir as its cwd (new `cwd` argument to `proc.run`), so no path or text ever needs filter escaping.
  - The pinned font is checked against `font_sha256`, copied into a fresh `fonts/`, re-hashed, and the copy is removed after the run.
  - `captions.ass` is published with the render. The render manifest records the font asset and the hash of `captions.ass`.
- **Fonts (`app/fonts.py`).**
  - Reads the family (name ID 1, which libass matches; not ID 16) and the weight (OS/2) from single TTF/OTF files.
  - `install_font` copies into `library/fonts/{asset_id}` atomically. It refuses to overwrite another font's file or reuse its ID.
  - The render stage resolves the font asset. A missing font gives `font_missing`; a different file gives `font_mismatch`.
- **Fix outside captions.** Short (< ~3 s) all-silent audio made loudnorm output NaN, and the AAC encoder failed. Any short silent clip failed to render, for example a muted VOD stretch. Non-finite samples after loudnorm now become 0, which costs about 0.2 s per minute of audio.
- **Week 1 gate script.** It installs the system Arial Bold as `font_01` (`--font` overrides it), and `captions_drawn` is now true.
- **Tests.** 236 backend tests pass.
  - `tests/unit/test_captions.py`:
    - T08: braces, backslashes, `\N`, newlines, NUL, emoji and CJK give no override blocks beyond the compiler's own and no extra Dialogue or Style lines; the text is shown literally.
    - T09: path and filter values in IDs and colours, and unknown `filter` / `fontsdir` / `path` fields, are rejected. Spec text never reaches the argv. No `shell=True` or `os.system` anywhere in `app/` or `scripts/`.
    - Timing: frame boundaries against ffmpeg's truncated ms for 2700 frames, grouping, cuts, pauses, sub-frame words, styles, and the font name table.
  - `tests/integration/test_captions_render.py` (real libass):
    - An injected hook (`{\c&H0000FF&\fs200}RED\N{` + newline + emoji) is drawn white on one line, with no red.
    - A braces word is drawn literally.
    - Captions appear on exactly the expected frames, and the spoken word is yellow.
    - The highlight moves on frame 111.
    - A render job uses the font asset and publishes `captions.ass` and the manifest hashes.
    - A missing or mismatched font fails the job.
    - `install_font` never overwrites another font.
  - `tests/integration/test_renderer.py`: short silent audio renders as silence, and a beep survives normalization.
- **verify-render.** All three presets were rendered from `facecam_layout.mp4` with captions and a hook (the `scripts/week1_gate.py` specs plus words across the clip).
  - Every output is h264/aac, 1080×1920, 30 fps, 300 frames.
  - Frames at 10/50/90 % and contact sheets are in `tmp/frames/{stacked-facecam,talking-head,safe-fit-blur}/` (`f10.png`, `f50.png`, `f90.png`, `sheet.png`). Looked at:
    - Stacked: hook fully visible over the face, captions at the seam (y ≈ 0.40), no gap row.
    - Talking-head: hook at y ≈ 0.10, captions at y ≈ 0.70.
    - Safe fit: hook above the strip, captions below it, blurred fill top and bottom.
    - The hook and captions sit inside the frame with margin, `{again}`, `{IS}` and `BACK\SLASH` are drawn literally, and the highlight moves word by word.
    - Stacked `f50.png` has no caption, because 5.0 s is the cut and the next word starts 100 ms later.
  - Flash + beep (two segments, with captions and a hook): flashes at output 2.0 s and 4.5 s, beep onsets at 2.00002 s and 4.50002 s, so A/V are within one frame.
- **Review subagent.** It found no escaping hole. Fixed:
  - Boundaries were one frame late on about 2 % of frames.
  - Sub-frame words vanished from the line.
  - The ID 16 family name made libass pick a system font instead of the pinned copy.
  - A regular-weight font was faux-bolded (Bold = 400 means 700 to libass).
  - `install_font` could overwrite another font's file.
  - A stale `fonts/` dir was not cleared and the copy was not re-hashed.
  - The T09 shell scan did not cover `scripts/`.
  - The manifest did not record `captions.ass`.

  Not changed:
  - The emoji box (see Spec proposals).
  - `command.json` records `"cwd": "."`, meaning the render folder.
  - The highlight stays on a word through pauses inside its line, up to the 700 ms line break. I read "the word being spoken" as the current word of the line.
- **Uncertain.**
  - libass also has the system font provider (CoreText), so a pinned font whose family name is also installed system-wide could in principle resolve to the system copy. With Arial Bold they are the same face.
  - On bright yellow footage the yellow highlight relies on its 4 px black outline for contrast. It is readable on the fixture bars.
  - Glyphs missing from the pinned font (emoji, some CJK) depend on the machine's fallback fonts.

## 2026-12-04 W1-G

**Week 1 gate: PASSED.** Three valid 1080×1920 clips, one per preset, were rendered from a local fixture with hand-written specs, through the worker process, and exported. No app code changed this run.

- **Pre-check.** `uv run pytest -q` gave 236 passed. `tests/integration/test_week1_gate.py` runs the same script in CI.
- **Run.**
  - Fixtures: `bash scripts/make_fixtures.sh tmp/fixtures-w1g`.
  - Gate: `uv run --project backend python scripts/week1_gate.py --fixtures tmp/fixtures-w1g --data-dir tmp/gate-w1g`. It exited 0 with `ok: true` and `result: ready` after 8.4 s.
  - The report is in `tmp/gate-w1g/gate_report.json` and the worker log in `tmp/gate-w1g/worker.log`.
  - All 3 render jobs and 3 export jobs ran in the real `python -m app.worker` process and succeeded.
- **Exports** (`tmp/gate-w1g/outbox/`):

  | Preset | Export |
  | --- | --- |
  | stacked-facecam | `exp_030f12656ed7a2d3` |
  | talking-head | `exp_b6ace77372565d2e` |
  | safe-fit-blur | `exp_e362bf7da1cfdb35` |

  Each export folder holds exactly `clip.mp4`, `manifest.json` and `metadata.txt`. ffprobe: h264/aac, 1080×1920, 30 fps, 300 frames. The manifest pins revision 1, and its SHA-256 matches `clip.mp4`.
- **verify-render on the exported files.**
  - Frames are at 1/5/9 s (10/50/90 %), plus `t2s.png` at 2 s, with a contact sheet per preset, in `tmp/frames/w1g/<preset>/`. I used a subfolder so the W1-R2 frames in `tmp/frames/<preset>/` are kept. The helper is `tmp/w1g_verify.py`.
  - I opened each PNG and looked at it:
    - **stacked-facecam: pass.**
      - The face (smptebars) fills the top 38 % and the gameplay fills the rest, with no gap row.
      - The hook "He did NOT see that coming" is fully visible at the top.
      - Captions sit at the seam, below the face. The highlight moves from WHAT (1 s) to THAT (2 s).
      - The cut at 5 s is clean on the contact sheet.
    - **talking-head: pass.**
      - The frame is full, with no bars.
      - The hook `Chat was right {again}` sits at y ≈ 0.10, braces drawn literally.
      - Captions sit at y ≈ 0.70.
    - **safe-fit-blur: pass.**
      - Blurred fill is above and below the full 16:9 picture.
      - The hook is above the strip and the captions below it.
      - The fixture's burned timecode reads 26.000, 30.000 and 34.000 at 1, 5 and 9 s, which matches source in = 25 s. The facecam jumps to the top-left at 30 s, as built.
  - **A/V sync.** A flash+beep clip with two segments (1–4 s and 6–9 s) also went through the worker and was exported, in `tmp/gate-w1g-sync/`. The flashes land at 2.0 s and 4.5 s and the beeps at 2.00002 s and 4.50002 s, a difference of 0.02 ms, including after the cut.
- **Review subagent.** It found no defect in the gate result. Its process points (write the entry, record the frame checks) are covered by this entry. I left its three weaker points unchanged and list them as limits below.
- **Limits and uncertain.**
  - The gate specs only have 6 words, from 0.2 to 3.15 s of seg_01, so only the 1 s and 2 s frames show captions. The 50 % and 90 % frames show none. Captions across a full clip, including after a cut, were checked in W1-R2 with the same specs plus more words.
  - In talking-head, the "face" is the centre of the bars, because the fixture has no large face. So "captions do not cover the face" was not really tested for that preset.
  - In the report, `captions_drawn: true` is a constant, not a measurement. The frames are the evidence.
  - On the yellow bar, the yellow highlight relies on its outline (already noted in W1-R2).

## 2026-12-04 W2-I1

Ingest stage: a Twitch VOD URL becomes an audio asset, plus a chat asset when chat can be fetched. The VOD then becomes `ready`. Commit e8f2843.

- **`app/media.py`**
  - `parse_twitch_vod_url` is the allowlist. It accepts only `https` on `www.twitch.tv` or `twitch.tv`, with path `/videos/<digits>`. It rejects:
    - credentials, including a bare `@`,
    - IP literals,
    - any other host, port, scheme or path,
    - backslashes, whitespace, control characters and non-ASCII,
    - URLs longer than 2048 characters.

    The query and fragment are ignored. Callers get the canonical URL, with leading zeros in the ID stripped.
  - yt-dlp runs with `--ignore-config --no-plugin-dirs --no-cookies --no-cookies-from-browser --no-cache-dir --no-playlist --use-extractors twitch:vod`. Arguments are always an argv list run in the job's own process group, so the job can be cancelled.
  - The first step is `--dump-single-json`, which downloads no media. `check_resolved` then requires all of:
    - extractor `TwitchVod`,
    - `webpage_url` and `original_url` that pass the allowlist,
    - the same VOD ID.

    A still-live VOD is refused (`vod_live`). The download step uses `--load-info-json` on that saved JSON, so it fetches exactly what was checked.
  - Format choice: `Audio_Only` if offered, else the lowest video rendition (pipeline step 1). Either way, the audio is copied into `.m4a` with ffmpeg (`-c:a copy`), probed (`probe_audio`), and fully decoded (`decode_check_audio`) before publishing.
  - `check_disk` runs before any download. Need = 2 × the estimated download (download plus remuxed copy) + 16 kHz PCM for ASR + 64 MB for chat, plus a 5 GB reserve. Otherwise it fails with `disk_space` and no retry.
  - Chat: the `ChatSource` protocol with `TwitchGqlChat`. Any network or format problem, a page with no cursor, the 50 000-page cap or the 30-minute cap raises `ChatUnavailable`. Cancelling raises `Cancelled`, not "unavailable".
  - yt-dlp errors: 429, 5xx, timeouts and connection errors are transient (retried up to twice). Everything else (missing VOD, sub-only) waits for you.
- **`app/ingest_stage.py`**
  - `request_ingest` validates the URL before writing any row (T14). It then creates the `vods` row (`importing`) and the `ingest:{vod_id}` job, and reuses a VOD for the same URL that is importing or ready.
  - `IngestStage` writes everything into `tmp/{job_id}/`. Audio shorter than the metadata duration by more than 12 s fails as `audio_incomplete` (transient). Files are fsynced, then renamed into `media/{vod}/audio/{asset}.m4a` and `media/{vod}/chat/{asset}.json`. Asset rows and `vods.state = ready` commit with the job's success.
  - `vods.duration_ms` comes from the probed audio.
  - Chat JSON holds `{t_ms, text}` per message, in VOD time. Usernames are not stored.
- **`app/jobs.py`**: `end_ingest` sets the VOD to `failed` when ingest fails, is cancelled or is interrupted, but not while a retry is queued. A manual retry sets it back to `importing`. Cancelling a pending ingest also fails the VOD.
- **`app/worker.py`**: `ingest` is now a default stage. On startup the worker deletes `media/*/audio|chat/ast_*` files that have no asset row (a crash between the rename and the commit).
- **Tests**
  - `tests/unit/test_ingest_url.py`: T14 URL cases, rejection before any VOD or job row exists, the redirect and resolve checks, the locked-down argv, live status, error classification, format choice, the disk check, and chat paging and failures with a fake transport.
  - `tests/integration/test_ingest.py` runs the real worker with fake yt-dlp and fake chat, and real ffmpeg on generated 3 s files:
    - audio-only download with chat,
    - **T15**: chat fails, the job succeeds, the VOD is ready, there is no chat asset, and chat is marked unavailable with the reason,
    - fallback to the lowest video rendition,
    - **T14**: an off-list resolved URL fails with `url_rejected` with no download and no chat call,
    - the disk check fails before download,
    - a transient retry keeps the VOD `importing`,
    - truncated audio and corrupt audio,
    - a live VOD,
    - retry and cancel,
    - the orphan-file cleanup.
  - Full backend suite: 341 passed.
- **Not checked**: no render or UI change, so verify-render and screenshots were not needed.
- **Review subagent.** Fixed:
  - no decode check before publishing,
  - a missing `live_status` (yt-dlp leaves it unset on a finished VOD with no thumbnail) was treated as live,
  - a 1 % duration tolerance, about 2.4 min on a 4 h VOD (now 12 s), and `duration_ms` taken from yt-dlp instead of the probe,
  - `/videos/0042` and `/videos/42` were treated as different VODs.

  It also noted that `check_resolved` cannot see real HTTP redirects. The `twitch:vod` extractor uses Twitch's API rather than following the page URL, so the main guard against going off the list is the canonical URL plus `--use-extractors twitch:vod`. I updated the docstring to say so.
- **Uncertain**
  - Nothing was run against live Twitch in this run; CI never calls it. Real yt-dlp output (Audio_Only extension and codec, `live_status`) is assumed from W1-X1.
  - The GraphQL chat endpoint is unofficial. Twitch's integrity checks may block it. In that case every VOD gets "chat unavailable", which T15 allows. W2-G will show which happens.
  - Media fragments come from Twitch's CDN hosts, not twitch.tv. The allowlist covers the source URL only.
  - Import-path ingest (component contract "URL or import path") is not built; this task covers only the URL. Nothing chains after ingest yet: queueing manual-mode jobs belongs to W2-M1.

## 2026-12-04 W2-A1

ASR interface, fake adapter and a benchmark of local backends. No backend is chosen; that is W2-A2 (`[needs-human]`).

- **`app/analysis/asr.py`**: the `AsrBackend` protocol, `AsrResult`/`AsrWord` (file-relative ms; `words == ()` means confirmed silence, failure raises `AsrError`), `normalize_words` (every real adapter's raw output goes through it), and `FakeAsr`. Nothing is added to `pyproject.toml`.
- **`scripts/experiments/asr_bench.py`**: `run` (one backend per throwaway `uv run --no-project --with <pkg>` env) and `compare` (RTF, WER and word-start agreement against a reference run).
- **Tests**: `tests/unit/test_asr.py`, 22 cases including a Hypothesis property and a case built from shapes seen in the benchmark (whisper.cpp's empty token, hallucinated words piled at the window end). Full backend suite: 363 passed.
- **Sample**: `tmp/asr_bench/sample_a.wav`, 120 s, 16 kHz mono, Lacy talking over game audio. It was cut from W1-X1 section audio by the earlier partial run; the exact offset was not recorded. Results: `tmp/asr_bench/results/*.json` (local only).
- **Machine**: Apple Silicon Mac, Metal available, no NVIDIA GPU. So WhisperX only runs on CPU here.

### Results (warm transcribe of 120 s; best of 2)

| Run | Warm s | RTF | Est. ASR per VOD (40 min of windows) | Peak RSS MB | WER vs large-v3 | WER vs WhisperX | Word-start Δ vs WhisperX, median / p90 ms |
|---|---|---|---|---|---|---|---|
| whisper.cpp large-v3-turbo (pywhispercpp, Metal) | 5.6 | 0.047 | ~2 min | 1077 | 7.1 % | 5.5 % | 304 / 1073 |
| mlx-whisper small | 2.8 | 0.024 | ~1 min | 1419 | 14.2 % | 11.6 % | 125 / 904 |
| faster-whisper small.en (CPU int8) | 10.7 | 0.089 | ~4 min | 1992 | 13.0 % | 12.8 % | 105 / 469 |
| WhisperX large-v3-turbo (CPU int8 + wav2vec2 align) | 23.6 | 0.197 | ~8 min | 2936 | 11.8 % | — | — |
| mlx-whisper large-v3-turbo | 28.4 | 0.237 | ~9.5 min | 2457 | 8.3 % | 14.0 % | 107 / 479 |
| faster-whisper large-v3-turbo (CPU int8) | 53.1 | 0.442 | ~18 min | 2212 | 11.2 % | 15.9 % | 104 / 505 |
| mlx-whisper large-v3 (reference) | 75.5 | 0.629 | ~25 min | 2401 | — | 12.2 % | 193 / 610 |

There is no human transcript or hand-marked word times, so "WER" is disagreement with another model, and the timing columns are disagreement too, not error. Much of the WER is punctuation and token splits ("Re -post", "502 ,000", "y 'all"), not misheard words. By reading the transcripts: every large model got the speech right ("Heinz and Webster", "number two global fan for Drake"). The small models are close but miss some words (mlx small drops "Oh wait, let me film a clip real quick"; small.en writes "Hines" and "five hundred and two thousand").

### What the transcripts show
- **Hallucinations at a cut-off window end.** The sample ends mid-word. The whisper DTW backends (mlx, faster-whisper) add 3–14 invented words in the last 0.4 s ("I have a feeler. I have a feeler. anywhere. Thank you."; "on the web. I'm the number one artist in this place. Here we go."). WhisperX's alignment step and whisper.cpp did not. Every real ASR window will be cut like this. `normalize_words` keeps them (they are inside the file), so W2-A2 or W2-C1 will need a rule, e.g. drop low-probability or zero-length words in the last ~0.5 s, or pad windows and trim.
- **Token splits.** mlx and faster-whisper split numbers and contractions into separate "words" ("502" + ",000", "y" + "'all"). Captions (W2-C1) must join a token with no leading space onto the previous word. whisper.cpp and WhisperX give whole words.
- **whisper.cpp timing is the loosest.** It uses token timestamps, not DTW or alignment. Its p90 disagreement is about 1 s against WhisperX and 0.7 s against large-v3. For the spoken-word highlight, that may look visibly off.
- WhisperX moves some word starts a lot relative to all the others (for example "I am" at 107.4 s, where every whisper model says 105.8 s). Forced alignment is usually the most precise, but on this sample I can't tell who is right without listening.

### Recommendation (not a choice)
Two candidates are worth a real caption check in W2-A2:
1. **whisper.cpp large-v3-turbo on Metal.** The fastest by far for large-model accuracy (~2 min of ASR per VOD), lowest memory, whole words, no tail hallucination on this sample. Risk: word timing. Check by eye whether the highlighted word drifts on a rendered clip. If it does, its `dtw` option or a separate alignment pass are the fixes to try.
2. **WhisperX large-v3-turbo on CPU.** Forced-alignment word times (the spec's named option) and alignment dropped the hallucinated tail. About 8 min of ASR per VOD, ~3 GB RAM, and heavy dependencies (torch, pyannote; it needed Python 3.12 in the throwaway env).

mlx-whisper large-v3-turbo is a middle option (good timing agreement with the other whisper runs, ~9.5 min per VOD), but it hallucinated at the window end. The small models are fast enough to be a fallback but miss words. faster-whisper large on CPU is too slow here.

A fair test for W2-A2: render the same 30 s clip with captions from options 1 and 2 and watch the word highlight.

### Checks
- The review subagent found these, all fixed:
  - huge finite times overflowed `round()` (would crash instead of raising `AsrError`),
  - a word pushed by an overlap could start exactly at `duration_ms`,
  - `FakeAsr`'s fixed-list path skipped `normalize_words`, so a test could get words outside the window,
  - the bench script didn't check sample width, ignored `--language` for WhisperX, and rounded the p90 index down.

  Disagreements:
  - `AsrResult.cache_identity()` lives on the result, so it can't build a key before running ASR, and `language=None` (auto-detect) doesn't record the detected language. Building and checking the cache key is W2-A2 work (T16 and cache reuse). The adapter must report the detected language there.
  - `isinstance(x, AsrBackend)` doesn't check the signature. That is accepted; it is a light runtime check.
- No render or UI change, so verify-render and screenshots were not needed.

### Uncertain
- Times are from a single sample. `faster-whisper small.en` and `mlx-whisper small` ran at the same time as each other, so their numbers may be a little slow.
- The "load s" column includes the first model download (faster-whisper large-v3-turbo shows 1.3 s because it was already cached), so it is not a fair load time.
- For mlx, `load_model` warms the cache but the first `transcribe` loads the model again. `compare` uses the faster of 2 runs, so the warm times above are real; mlx peak RSS may be overstated.
- The models were downloaded to the user's caches (`~/.cache/huggingface`, the pywhispercpp model dir, and `~/.cache/torch` for the 360 MB wav2vec2 aligner). Those are outside the repo and not cleaned up.

## 2026-12-04 W2-C1

Word-timed captions from transcript words, built against the fake ASR adapter (W2-A2 is still `[needs-human]`).

### What changed
- New `backend/app/caption_words.py`:
  - `Transcript` holds the words of the windows that were transcribed, in VOD time, plus the windows that failed and their errors. `Transcript.from_windows` moves window-relative ASR words to VOD time and clips words that run past the window end. The WAV can run a few ms long because of audio frame rounding, and that used to crash.
  - `build_caption_words(segments, transcript)` turns each word into ClipSpec caption words. It intersects the word with each segment and rebases it to that segment's start, drops words inside a cut, joins split tokens into one word, and gives a zero-length word 1 ms. It returns at most one warning:
    - `no_speech`: the whole clip was transcribed and nobody spoke.
    - `asr_failed`: no part of the clip has a transcript.
    - `asr_partial`: part of the clip has a transcript; the words that exist are kept.
  - Each warning has `as_json()` (`code`, `message`, and an optional `detail` holding only the errors of failed windows that overlap the clip), ready for `clips.warnings_json`.
- `app/analysis/asr.py`: `AsrWord` and `RawWord` have a new `joins_previous` flag. The adapter sets it (whisper marks a new word with a leading space). `normalize_words` keeps the flag only when the word just before was kept, so a token never joins across a dropped word or across windows.
- `app/captions.py` (the W1-R2 compiler) behaves differently now. A word is lit only on frames inside its own interval. During a pause of 700 ms or less inside a line, the line stays on screen with no word lit. Before, the highlight stayed on the previous word until the next one started, which broke T17. One W1-R2 unit test was updated to match, and another one's words now touch.

### Checks
- Tests: T17 and T18 are in `tests/integration/test_caption_timing.py`; T19 and the mapping/joining/validation tests are in `tests/unit/test_caption_words.py`. All 396 backend tests pass.
  - T17 goes from fake ASR on a window through to rendered frames. Its first segment is 1990 ms, so the frame quantization at the cut is exercised. It includes a 300 ms pause inside a line, a joined "502,000", a word inside the cut, and words clipped at the cut and at the clip end. On every one of the 120 frames it checks that text is present exactly when expected and that the lit word is the one whose interval holds that frame.
  - T18 has three segments, each holding a flash and its beep. The flashes land on frames 30, 60 and 90, and the beeps start within 1/30 s.
- verify-render, run twice (before and after the compiler change), with `tmp/verify_c1.py`. Caption words came from fake whisper-style tokens through `build_caption_words`.
  - Every preset: h264 + aac, 1080x1920, 30 fps, 300 frames.
  - Frames are in `tmp/frames_c1/<preset>/` (f10, f50, f90, joined, sheet). I looked at them:
    - No flat bars; safe-fit has its blurred fill.
    - Captions are readable and inside the frame: at the seam in stacked, at y≈0.70 in the other two.
    - The hook is fully visible at the top.
    - Stacked has no gap row.
    - "502,000" and "Y'ALL" show and light as single words. Exactly one word is lit at a time, or none during the brief pauses between words.
  - stacked f50 has no caption. That frame is the first frame after the cut at 5.0 s and falls in a 33 ms gap between words, so this is correct.
  - Sync, flash + beep after two cuts: flash frames are [30-32, 60-62, 90-92] and beeps start at 1.000, 2.000 and 3.000 s.
- Review subagent findings:
  - Fixed:
    1. The highlight stayed on through pauses, against T17.
    2. A word past the window end crashed `from_windows`.
    3. Errors weren't tied to windows, so an unrelated window's error could show up as the detail, and a clip outside every window was reported as failed with no reason. Failures are now `failed` windows, and the detail says "Not inside any transcribed window." when that is the cause.
    4. Test gaps: frame rounding was never exercised, not every highlight switch was checked, and T18 could hit an IndexError on silent audio.
  - Not changed:
    - Truncating to 100 characters could split an emoji. Real words are never that long.
    - `VodWord` is strict, so numpy integers would be rejected. Adapters must pass plain ints.

### Uncertain / open
- How I read T17: "show a word" means the *lit* word. The whole line (1–3 words) is still drawn from its first word's start, so the coming words of a line are visible before they are spoken. That is the usual caption style and matches the spec's per-word highlight. If T17 means each word must not appear at all before it is spoken, the compiler would need to reveal words one at a time.
- Nothing calls `build_caption_words` from app code yet. The packager and the job that writes `warnings_json` come with W2-M1, and the window transcription (catching `AsrError` per window into `failed`) comes with W2-A2. The T19 path from "ASR raised" to "warning stored on the clip" is only tested through a test helper so far.
- A `no_speech` warning on a clip would make it `needs_attention` (SPEC: valid video with warnings). That is honest but may flag clips that are fine. Decide when W2-M1 wires up clip status.
- The hallucinated words at a cut-off window end found in W2-A1 are still not handled. That belongs to W2-A2 (pad windows and trim, or drop low-probability words near the end).
- A word that straddles a cut, or spans two touching segments, appears in both. This follows "intersects and rebases".

## 2026-12-04 W2-P1

Streamer profile table, frames endpoint, layout fallback rule, and a draft Lacy profile.

### What changed
- **Migration 0002**: adds `streamer_profiles.confirmed` (bool, default false). The spec's data model doesn't list this column; the task asks for it. Layout never uses a draft.
- **`app/layout.py`**: `decide_layout(profile, source_w, source_h, frames_agree=None)` returns a preset, a reason code and a readable reason. Every fallback is `safe-fit-blur`, with one of these reasons: no profile, a draft, no source size, different geometry (T21), the profile chose safe fit, a missing or invalid box or a box under 2 px, or frames that disagree. "Geometry" means the aspect ratio within 1 %, because boxes are normalized and a 720p rendition of the same stream still fits. Nothing calls it yet; packaging comes in W2-M1.
- **`app/main.py`** (the first FastAPI app): `GET/POST /profiles`, `GET/PATCH /profiles/{id}`, and `GET /vods/{id}/frames?t=ms,ms,ms`. Errors use `{code, message, retryable}`. The database is migrated on startup, not at import. Profile rules:
  - Boxes need a source size.
  - `stacked-facecam` needs both boxes; `talking-head` needs a face box.
  - In a PATCH, null clears a field.
  - A PATCH that changes the boxes, the source size or the preset resets `confirmed` to false unless the request also sends `confirmed`.
  - `rights_confirmed: true/false` sets or clears `rights_confirmed_at`.
- **`app/frames.py`**: grabs one frame with ffmpeg (argv only, read from a pipe) from a `source` or `section` asset on the VOD timeline, using the renderer's seek rule. The endpoint returns JSON:
  - `frames[]` with `data:image/jpeg;base64` URLs,
  - `available` covered ranges, so the UI can pick times,
  - with no `t`, 3 times spread over the fetched video (one per section when there are three).
  - At most 3 frames per request. A bad or missing section is skipped; 409 only when none is usable.
- Dependencies added: `fastapi`, `uvicorn`, and `httpx` (dev).

### Lacy draft profile
- Saved in `data/app.db` as `prf_1d3e896acc02e5e7`, `confirmed=false`, preset `stacked-facecam`, source 1920x1080:
  - face `{x:0, y:0, w:0.268, h:0.268}`
  - game `{x:0.2865, y:0, w:0.427, h:1.0}`
- Frames are in `tmp/profile/`: 12 frames (2 per W1-X1 section), and the 3 I used with the boxes drawn on (`2946439768_1_55s_boxes.jpg`, `2946439768_2_55s_boxes.jpg`, `2947333708_1_20s_boxes.jpg`, stacked in `sheet_boxes.jpg`). Also `proposal.json`. The helper scripts are `tmp/profile_*.py`.
- What the frames show:
  - Lacy's layout is **not fixed**. 5 of 12 frames have the facecam top-left over watched content, with chat at the top right. 3 are full-screen camera. In VOD 2944697080 he watches another streamer's GTA stream (that streamer's own cam) or sits in a game lobby with his cam bottom-left. In one frame his cam is top-right.
  - The top-left cam is 540x304 px in VOD 2946439768 and 516x290 px in VOD 2947333708. I proposed the smaller box, so on 2946439768 it trims about 25 px right and 14 px bottom.
  - The game box is the centre column (550–1370 px). It excludes the cam and the chat overlay and holds vertical videos and posts. Chat sometimes overlaps the cam area.
- For W2-P2: because the layout changes within a stream, a confirmed stacked profile will crop wrongly on full-cam or game segments until the Week 4 face check (T37) exists. Consider whether Lacy's default should be stacked or safe fit.

### Checks
- Tests: `tests/unit/test_layout.py` (23, including T21 with four other geometries) and `tests/integration/test_api_profiles.py` (33). The frames tests use a fake section with pts starting at 1.0 s and offset 100 s: the flash is lit at VOD 103.05 s and dark at 102.9 s and 103.2 s; times before the first keyframe are rejected. All 452 backend tests pass.
- No render or UI change, so verify-render and screenshots were not needed. I looked at the profile frames and box overlays myself (above).
- Review subagent: no blocking defects.
  - Fixed:
    - One unreadable section blocked frames for the whole VOD.
    - The frame timeout returned 503; it is now 409 with `retryable: true`, to stay inside the spec's error set.
    - Changing the boxes kept `confirmed=true`.
  - Not changed:
    - `profile_json` shows a corrupt stored box as null. The API can't store one.

### Uncertain / spec notes
- **No media work inside a request**: the frames endpoint runs ffprobe on each of the VOD's video assets, then a 1-frame ffmpeg decode for each requested time (at most 3), all inside the request. The spec defines this GET as returning frames, so I took it as an exception.
- The spec says the endpoint returns "JPEG frames". I return JSON with JPEG data URLs, so one call gives 3 frames plus the covered ranges.
- A confirmed profile is used even though "sampled frames agree" can't be checked yet (no detector until T37). The reason text says "Frames were not checked."
- Reading "matches the source geometry" as the aspect ratio is my interpretation.

## 2026-12-04 W2-M1

Manual-mode generations, from the API through to exported clips. Commit `b5d7ba4`.

### What changed
- **API** (`app/main.py`):
  - `POST /generations` returns 202 with `{generation_id, vod_id, created}`.
    - Needs the `Idempotency-Key` header. The same key with the same body returns the same generation (`created: false`); the same key with a different body gets 409.
    - The body is strict: unknown fields, `"true"`, `0.5` and `"0"` are rejected.
    - Up to 12 intervals. Each is 1–90 s, counted in 30 fps frames, with an optional `hook_text` of at most 40 characters (blank means no hook).
    - Returns 422 for: `permission_confirmed: false`, an off-allowlist URL, `mode: auto` (Week 3), and `import_path` (not supported yet).
    - Optional `overrides.profile_id`; its profile must have rights confirmed, or 409.
    - A rejected request creates no rows and no jobs.
  - `GET /generations` (paginated, newest first), `GET /generations/{id}` and `GET /generations/{id}/clips`.
    - A generation reports its state, stage, counts (selected, ready, warning, failed) and errors.
    - Clips come in request order, with status, preset, warnings, hook text, render link, export, and the error for a failed clip.
  - `GET /renders/{id}/file` (served inline) and `GET /exports/{id}/file?file=clip.mp4|metadata.txt|manifest.json` (served as a download).
    - HTTP Range works through Starlette's `FileResponse`: 206, 416 for a bad range.
    - 409 when not ready, 410 when the file is missing or a different size. Paths come only from database rows.
- **`app/generations.py`**: request validation, idempotent create, and the generation state.
  - The state is derived from clip statuses: completed / partial / failed / cancelled, otherwise running or queued.
  - Each stage stores the derived state when it changes a clip.
- **Pipeline after ingest** (`app/pipeline.py`):
  - When ingest commits the VOD as ready, it queues `transcribe` for every waiting generation in the same transaction.
  - `transcribe` (one job per generation):
    - Merges ±60 s windows around the intervals, clamped to the VOD.
    - Hands them to a `Transcriber` interface and writes a `words` asset under `derived/{input_hash}/`. A complete transcript is reused.
    - Then queues one `package` job per clip.
    - **The default transcriber is `NoAsr`**, because W2-A2 is `[needs-human]`. It marks every window failed, so clips render without captions and carry the `asr_failed` warning.
    - A transcriber that raises is treated the same way: a warning, not a failed generation.
  - `package` (one job per clip):
    - Reuses a fetched video asset that covers the interval. Otherwise it downloads a section through `YtDlpSections`: `--download-sections *A-B` in whole seconds, padded 5 s, from the best rendition up to 1080p, with a disk check first.
    - Decides the layout with `decide_layout` and builds ClipSpec revision 1 (`app/packager.py`, pure and deterministic).
    - The section is renamed into `media/{vod}/source/`. The section asset, the spec, the render job and the clip's warnings commit with the job's success.
- **Clip status**: a clip with warnings becomes `needs_attention` instead of `ready`.
- **Generation state**:
  - It stays `running` while any of its exports is pending or running.
  - A failed ingest fails all of its clips.
- **Worker recovery** also removes unrecorded `source/ast_*` section files and `derived/*/words_ast_*.json` files.

### Checks
- **Tests**: 522 backend tests pass.
  - `tests/integration/test_manual_pipeline.py` runs the API and the worker. yt-dlp, chat and ASR are faked; ffmpeg, the renderer and the export are real.
    - **T20**: 5 intervals give 5 ready, exported clips. The same request sent again returns the same generation and creates no new jobs. Also checked: section reuse, the packaged spec, and Range requests on render and export files.
    - **T22**: one render fails on purpose. The generation is `partial`; the other 4 are `needs_attention` (safe fit and no ASR) and exported.
    - Also: a failed ingest fails all 5 clips, and a crashing ASR still leads to packaging.
  - `tests/integration/test_api_generations.py`: validation, idempotency, the ready-VOD race, and the file status codes.
  - `tests/unit/test_packager.py`: packager determinism and presets, window merging, section padding, the state table.
- **verify-render** (the packaged layouts are a render change):
  - Ran one generation per preset through the API and the worker on `facecam_layout.mp4`, using `tmp/w2m1/verify_pipeline.py`.
  - All three are h264/aac, 1080x1920, 30 fps, 300 frames.
  - Frames are in `tmp/frames/<preset>/w2m1_{1,5,9}s.png`, with `w2m1_sheet.png` contact sheets. I looked at all of them:
    - **stacked**: the face (the smptebars box) is at the top and the gameplay below, with no gap at the 730 px seam. The hook reads `{coming}` with the braces shown as text. The captions sit at the seam, with the spoken word in yellow.
    - **talking-head**: a full-frame cover crop. The hook is at y≈0.10 and the captions at y≈0.70.
    - **safe fit**: a blurred fill above and below the strip, the hook above it and the captions below it. The fixture's burned-in clock reads 00:00:26 at clip 1 s and 00:00:34 at clip 9 s for the interval starting at 25 s, so section offsets map correctly. The facecam moves to the top left after 30 s, which is expected for that fixture.
  - T18 (flash and beep within one frame) passes; the renderer is unchanged.
- **Review subagent** found 4 defects, all fixed with tests:
  - A request racing an ingest that had just finished left the generation stuck. Fixed by re-reading the VOD after the insert takes the write lock.
  - The generation became `completed` before the last export existed.
  - A failed ingest left the clips `queued`.
  - A transcriber exception failed every clip.
  - Also fixed: an identical replay is no longer re-validated, so it still returns the generation after the profile's rights are revoked.

### Uncertain / not done
- **The real section download is untested against Twitch.** W1-X1 used a URL plus `--download-sections`; this uses `--load-info-json` plus `--download-sections`, which yt-dlp should support. Check it at W2-G.
- Two simultaneous requests with **different** keys for a new URL can create two VODs: there is no unique constraint on `vods.source_url`. Left as is; it is a single-user app.
- Until W2-A2, every clip will be `needs_attention` with `asr_failed` (no captions). Until W2-P2 confirms the Lacy profile and the post sets `overrides.profile_id`, every clip is also safe fit.
- The hook overlay's `end_ms` is the interval length in ms, not rounded to frames. It is valid, and the ASS compiler clamps it to the clip.
- Not built here: cancel and retry endpoints and download-all (other tasks and weeks), and Host/Origin/CSRF checks (T45, Week 6).

## 2026-12-04 W2-U1

### What changed
- **Repo hygiene**:
  - The previous run's "partial work before usage limit" commit (4000544) tracked all of `web/node_modules` (10,537 files), because there was no ignore rule.
  - `.gitignore` now covers `node_modules/`, `.next/`, `next-env.d.ts` and Playwright outputs.
  - **Needs you:** run `git rm -r --cached -q web/node_modules && git commit -m "untrack web/node_modules"`. `git rm` is not in this run's allowed commands, so the files are still tracked (and still on disk).
- **Next.js 16 app in `web/`**:
  - The browser only calls Next. `/api/*` is rewritten to `$CLIPSTUDIO_API_URL` (default 127.0.0.1:8000), so the API needs no CORS.
  - `lib/api.ts` holds hand-written types matching `generation_json`, `_clips_json` and `GenerationIn`.
- **Home page `/`**:
  - A "Clip these timestamps" form: URL, a timestamps box, a streamer-layout select and the permission checkbox.
    - The timestamps box takes one clip per line, `start - end [hook text]`. Times are h:mm:ss, m:ss or seconds.
    - Bad lines are named by line number before anything is sent. API errors (`message`) are shown in the same box.
  - The "Generate" tab is visible but disabled until Week 3.
  - A recent-generations list.
  - One Idempotency-Key per distinct payload, so resending after a network error returns the same generation.
- **Gallery `/generations/[id]`**:
  - Polls the generation, then its clips (sequentially), every 2 s, and stops at a final state.
  - Shows status, stage, progress and generation-level errors.
  - Each clip card has an inline player (render file), rank, times, hook, status, warnings and failure reason.
    - **Download** gives the export's `clip.mp4`, falling back to the render if the export is not ready. **Post text** gives `metadata.txt`.
    - A failed export is labelled.
  - An unknown id gets a not-found page.
- **Playwright** (`web/playwright.config.ts`):
  - Starts `backend/tests/e2e_server.py` (from the previous partial run) on :8001 and `next dev` on :3100.
  - `e2e/manual-flow.spec.ts` = T23. `e2e/timestamps.spec.ts` holds the parser unit tests.
  - Installed Playwright's Chromium headless shell (~100 MB, in `~/Library/Caches/ms-playwright`); the task names Playwright.
- README: a Web section with commands and dependencies.

### Checks
- **Tests**: 522 backend tests pass (backend unchanged apart from the earlier partial commit). `npm run typecheck` is clean.
- **Playwright**: all 7 tests pass.
  - **T23** (24.5 s):
    - Client errors and an API error (an off-allowlist URL) are shown.
    - Submitting 5 timestamps lands on the gallery with 5 cards, and the hooks are shown literally (including `{braces}`).
    - The generation reaches Completed with "5 of 5 clips ready".
    - All 5 Download links are `/api/exports/{id}/file` and return 200 `video/mp4` with `ftyp`.
    - A Range request through the proxy returns 206.
    - A real browser download gives a .mp4.
    - The inline video loads.
    - There are no `/api/generations/{id}*` requests in the 5 s after the final state.
    - No `/clips/` navigation happens, and the home page lists the generation as 5/5 Completed.
- **Screenshots**: I looked at all of them, at desktop 1280 px and phone 390 px.
  - Files are `tmp/screens/w2u1-{home,home-errors,gallery-progress,gallery-done,home-recent}-{desktop,phone}.png`.
  - First pass: on phone the "Ready, check warnings" badge was clipped by the card edge, and on desktop the clip times wrapped mid-range. Fixed by shortening the label to "Check warnings", wrapping the meta row and keeping the times on one line; I re-checked both.
  - I also turned off Next's dev indicator, which covered the content.
  - Final look:
    - Home: form, errors box and recent list are readable at both widths.
    - Gallery: four columns on desktop and two on phone. 9:16 players show the safe-fit renders with hook and captions.
    - Progress: a "Queued · Downloading audio and chat" state with placeholder cards.
- **Review subagent**:
  1. Polling could stop with a stale clip list, because the generation and clips were fetched in parallel. **Fixed**: they are now fetched sequentially, generation first.
  2. Nothing tested that polling stops. **Fixed**: the test above.
  3. The "no editor" assertion cannot fail while no editor exists. Kept as a guard for Week 5.
  4. "Clips appear as they finish" is only covered by the progress screenshot, because the backend creates all clips up front. Not changed.
  5. A failed export was invisible. **Fixed**: now labelled.

### Uncertain / not done
- The Playwright test needs its ports free (8001, 3100) and runs `next dev` (Turbopack), not a production build.
- `next dev` writes `web/AGENTS.md` (Next's agent notes). It is committed so the tree stays clean.
- Not built (later tasks): download-all, editor, post logging, cancel and retry buttons, the auto Generate flow, Host/Origin/CSRF (T45).
- The phone layout uses two columns of small players. One column may suit watching better; it's worth a look at W2-G.

## 2026-12-04 W2-U2

The profile setup page, the post tracker page, and the posts API they need. Commit `c95a45f`.

### What changed
- **`/profiles/[id]`** (`web/app/profiles/[id]/page.tsx`, `web/components/BoxEditor.tsx`, `LayoutPreview.tsx`, `web/lib/rects.ts`):
  - Shows three frames from `GET /vods/{id}/frames`: one large editable frame and three thumbnails with the same boxes, so you can check them on each frame.
  - Drag on empty space to draw the active box, drag inside a box to move it, drag a corner of the active box to resize it. Pointer events work for mouse and touch. The "Exact numbers" panel edits the boxes in source pixels.
  - Choose a preset. A 9:16 canvas preview uses the renderer's cover math, without captions or hook.
  - Also edits name, credit, campaign rules and rights.
  - "Save and use this layout" stores the normalized boxes, the source size from the frames, the preset and `confirmed: true`. "Skip: use the safe fit" goes back and saves nothing.
  - `/profiles/new?vod=…&from=…` creates a profile and links that VOD. With no video, the page says so and still saves details.
- **`/posts`**: lists every post (clip, platform, link, posted time, notes) with a total of views. Each row can update its views. `?clip=&generation=` opens the "Log a post" form.
- **Gallery**:
  - A banner when the generation's streamer has no confirmed layout ("Set up this streamer's layout once for better clips." or "…not confirmed yet"). It links to setup.
  - A "Log post" button on each clip with a video.
- Top-bar nav (New clips, Posts). The home page links to the selected profile, or "Add a streamer".
- **API**:
  - `POST /clips/{id}/posts` (201), `PATCH /posts/{id}`, `GET /posts` (newest first, paged, optional `clip_id`) in `app/posts.py` + `app/main.py`. Sending `views` records `views_checked_at`; null clears both. Nothing touches the clip.
  - Additive fields, see Spec proposals.
- `npm run test:unit` (`web/playwright.unit.config.ts`) runs the pure helper specs without servers.

### Checks
- **Backend**: 550 tests pass. New `tests/integration/test_api_posts.py` (24, including T42: post logged and views updated, clip row unchanged), plus profile `frames_vod_id` and `vod_id` linking, and generation `profile`.
- **Web**: `tsc` is clean, and Playwright has 17 passing tests. `e2e/profile-posts.spec.ts` covers:
  - The banner, then setup: errors when nothing is drawn, and errors clear on edit.
  - Drawing the face box over the fixture facecam (within 8 px of 1490,760 400×300), moving it, setting exact numbers, drawing and resizing the gameplay box.
  - Saving; the API then has `confirmed`, 1920×1080, the boxes and rights. The VOD is linked, so the banner is gone.
  - A profile without video can still save details. Skip creates nothing. Unsafe `?from=` values (`//…`, `/\t/…`) are ignored.
  - Posts: client errors, a server rejection of `javascript:`, logging, updating views, and the clip unchanged.
  - The unit specs `rects.spec.ts` (including T05's 0.51 cover width) and `nav.spec.ts`. T23 still passes.
- **Screenshots** (I looked at all of them):
  - Files: `tmp/screens/w2u2-{posts-empty,gallery-banner,profile-new,profile-boxes,profile-saved,posts}-{desktop,phone}.png`, plus the re-shot `w2u1-*`.
  - First pass:
    - Old validation errors stayed after drawing the boxes.
    - Frame labels showed "0:02.333".
    - The phone side panel had gaps.
    - The saved screenshot caught "Loading frames…" with the button reading "Save details".
  - All are fixed and re-checked.
  - Final look:
    - Desktop: the editor is next to the preset and preview, and the stacked preview shows the fixture facecam above the gameplay column.
    - Phone: the frame, thumbnails and number fields fit at 390 px, and the preview sits beside the preset.
    - Posts: rows wrap cleanly on phone, and long URLs are ellipsised.
- **Review subagent**: 4 defects, all fixed:
  1. A profile made from the banner was not linked to the VOD, so the banner stayed and repeat setups duplicated profiles. Fixed with `vod_id` on create.
  2. Open redirect via `?from=/\t/evil`. `safeReturn` now rejects control and space characters.
  3. The post list stopped at 200. It now follows the pages.
  4. The inactive box's corners could be grabbed for a resize. Only the active box resizes now.

### Uncertain / not done
- Frames are the 3 default times over the VOD's fetched sections. The page has no time picker. The Lacy draft profile (`prf_1d3e896acc02e5e7`) has no linked VOD in `data/app.db`, so for W2-P2:
  - run one manual generation with Lacy selected, or
  - open `/profiles/new?vod=<id>` from a Lacy generation's banner.
  
  Either one gives the page frames.
- Saving a layout marks it confirmed straight away. There is no separate "save as draft" for boxes.
- I didn't write per-platform URL checks (for example, that a TikTok post URL is on tiktok.com).

## 2026-12-04 W3-S1

### What changed
- New `backend/app/analysis/signals.py` (pure, deterministic; not yet wired into a job stage, which is W3-F1):
  - **Bins**: `ceil(duration / 5 s)` from time 0. The last bin is duration-weighted, so chat counts are divided by its covered fraction.
  - **Chat**: messages per bin minus the mean of the valid bins in the trailing 10 minutes (time window). A bin with no valid history is masked, so bin 0 is always masked. A last bin shorter than 2.5 s is masked for chat (see review).
  - **Audio**: `decode_pcm16k` (ffmpeg argv, writes `.part` then renames) gives 16 kHz mono WAV. `loudness_bins` reads it one bin at a time and returns mean-square dBFS per bin, with a floor at −70 dB. Bins under 90% covered are NaN, which means masked. The trailing baseline is 120 s.
  - **Normalize**: z-score over valid bins, clipped to ±5. Fewer than 2 valid bins, or σ < 1e-8, makes the series inactive with every bin masked.
  - **Chat lag**: `shift_back` is 0–30 s in 5 s steps (default 15 s = 3 bins) and masks the tail. A series with every bin masked after the shift becomes inactive.
  - `compute_signals(duration_ms, audio_db=None|array, chat_times_ms=None|list, chat_lag_ms)` returns `Signals`. `None` means unavailable, with all bins masked. `to_json`/`from_json` is the `signals.json` format: masked bins are `null`, never 0.
- Tests:
  - `tests/unit/test_signals.py` (40, including Hypothesis): T24 signals half (constant, near-constant and empty series are inactive, with numpy warnings raised as errors) and T26 (15 s lag is exactly 3 bins, tail masked).
  - `tests/integration/test_signals_audio.py` (2): a real AAC file through ffmpeg, where the loud bin is found and a failed decode leaves no file.

### Checks
- Backend: 594 tests pass. No web, render or UI change, so there are no screenshots and no verify-render run.
- Review subagent: 1 confirmed bug, plus smaller items. Fixed:
  1. A 1 ms last bin turned one chat message into 5000/bin and squashed every real burst. That bin is now masked, and there is a regression test.
  2. `decode_pcm16k` wrote straight to `dst`. It now writes a `.part` file and renames it.
  3. A wrong WAV format raised `ValueError`. It is now `SignalsError`, like other unreadable audio.
  4. A shift that masks every bin left the series `active`. It is now inactive.
  5. Nits: an unused import, mask-aware T26 asserts, and `from_json` now validates the lag.

### Uncertain / not done
- **T24's other half** ("all weights 0 → no candidates") needs fusion and ranking. It is finished in W3-S2, the same way T03 was finished later.
- **Audio level**: plain mean-square dBFS, not K-weighted EBU short-term loudness. The spec says "short-term loudness change" but gives no window or weighting. The 120 s audio baseline is my choice; the spec gives 10 min only for chat. Both are worth tuning in Week 4.
- **Normalize runs before the chat shift**, so σ includes the k bins the shift drops. The effect is minor, and the spec lists the steps in that order.
- **Audio is assumed to start at VOD time 0** (the full Audio_Only asset, `offset_ms` 0). This is documented on `decode_pcm16k`. Section files are not a valid input.

## 2026-12-04 W3-S2

### What changed
- New `backend/app/analysis/score.py`, pure and deterministic. `rank(signals, weights, threshold=1.0, max_candidates=20, group_zscore=True)` returns a list of `Candidate(rank, start_ms, end_ms, peak_ms, score)`; `id` is `cand_<peak_ms>`. It is not yet wired into a job stage (that's W3-F1).
  - **Fuse**: `A_i` is the signals that are active, valid at bin i and have weight > 0. f = Σ w·z / √Σw². Empty `A_i` means masked, so all-zero weights give no candidates and never divide by zero. Weights must be finite and ≥ 0, keys `audio`/`chat`; a missing key means 0.
  - **Group z-score** (the spec's T25 fallback, on by default; see Spec proposals). Groups are bins with the same `A_i`. A group under 60 bins keeps its sqrt-rule value unless it is the largest group. A z-scored constant group is masked.
  - **Window**: a centred 30 s window, bins i−3..i+3 with the end bins at half weight (exactly 30 s), each scaled by its bin's duration weight. Only valid bins are averaged, and the window needs ≥ 15 s of valid weight plus a valid bin i. Bins outside the VOD count as invalid. Scores are rounded to 9 decimals so equal inputs tie exactly.
  - **Peaks**: local maxima ≥ threshold. A flat run counts once, at its middle; masked neighbours and VOD edges count as lower. Peak time is the centre of the bin's covered span. Candidate = peak ± 15 s, each edge clamped to the VOD (truncated, not shifted).
  - **Dedup**: sort by score descending, then earlier peak. Greedily drop IoU ≥ 0.5, keep ≤ 20, then rerank 1..n.
- Tests: `tests/unit/test_score.py` (41, including Hypothesis invariants) covers T24 (ranking half: zero weights, constant signals end to end, no sources), T25, T27 (direct and through `rank()`), T28 (IoU exactly 0.5 dropped, 0.49997 kept, separate peaks kept end to end), T29 (equal peaks come out earlier-first on every run; dedup doesn't depend on input order). It also runs the real `compute_signals` pipeline with a loud moment plus chat lagging 15 s.

### Checks
- Backend: 635 tests pass. No web, render or UI change, so there are no screenshots and no verify-render run.
- Review subagent findings, fixed:
  1. The T27 test skipped the group z-score. There is now an end-to-end `rank()` case.
  2. No test covered dedup at exactly IoU 0.5. Added.
  3. Short VODs lost the group z-score because of the 60-bin minimum. The largest group is now always z-scored.
  4. A peak could land in a bin with no score of its own, inside a gap. Such a bin is no longer eligible.
- Review findings I disagree with (recorded, not changed):
  - "The fallback was turned on without the spec's trigger (real VODs)." The spec makes T25 the check, and T25 fails without the fallback. The switch is kept for W3-EVAL, and the point is under Spec proposals.
  - "T25 pools 20 seeds." 40 near-equal peaks competing for 20 slots is a coin flip per peak, so one VOD has a share sd of about 0.11 and can't resolve ±10 points. Single seeds gave 0.35–0.60 with the fallback and 0.15–0.30 without it. Pooled over 20 seeds: within ±10 with the fallback; more than 15 points short without it (also tested).

### Uncertain / not done
- **The threshold of 1.0 applies to group-z-scored window scores**, not to the input z. A VOD with any structure will usually yield some candidates; how many is worth checking on real VODs in Week 4.
- **Near the VOD start/end** the window averages fewer bins, so a bump's edge bin can outscore its centre (the peak moves toward the edge). This follows "average valid bins only" literally.
- **T25's synthetic model**: one shared latent series plus independent noise per signal; chat masked for the second half. If peaks were only in audio (chat uncorrelated), chat would dilute those peaks in the chat half under any rule.
- **Not done here**: "Exclude raid, BRB or no-content stretches" and the second deduplication belong to W3-S3.

## 2026-12-05 W3-S3

### What changed
- New `backend/app/analysis/select.py`, pure and deterministic. It is not yet wired into a job stage (that's W3-F1). The ASR backend is still `[needs-human]` (W2-A2), so it is built against `Transcript` and tested with `FakeAsr`.
  - **ASR windows**: `asr_windows(candidates, duration)` gives ±60 s around each candidate, clamped and merged. `transcribe_candidates(candidates, duration, run_asr)` makes one call with those windows and makes no call when there are no candidates. A transcript with any window outside the plan raises `ValueError`. `merge_windows`/`ASR_PAD_MS` moved here from `pipeline.py`, which imports them (manual mode uses the same code).
  - **Boundaries**: a *sentence* boundary follows a word ending in `. ! ? …`, ignoring closing quotes and brackets. A *pause* boundary sits at a gap of ≥ 700 ms, or at a window edge with a gap of ≥ 700 ms. Joined tokens count as one word. Start = word start − min(150 ms, gap/2); end = word end + min(300 ms, gap/2).
  - **Refine**: each edge moves ≤ ±15 s, stays inside the candidate's transcribed window (or its planned window if that window's ASR failed) and the VOD, and the peak stays inside. Hard limit 10–90 s. Pairs are chosen by: in 20–60 s, then more edges snapped, then the smaller total move, then earlier. If no pair is valid (VOD < 10 s), the candidate is dropped.
  - **Select**: stable rank order. Clips that overlap an exclusion stretch are dropped. Nothing detects raid/BRB yet, so the list is empty by default, and an excluded clip never suppresses a lower-ranked one. Then dedup again (IoU ≥ 0.5), cap at 12, rerank 1..n; nothing is padded. `Selected.to_json()` keeps the candidate ID, the original edges and the snap kinds.
- Tests: `tests/unit/test_select.py` has 24 tests.
  - T30: near start, with and without words; near end, with and without words; a boundary outside the window is not used; VOD under 10 s is dropped; a 12 s VOD gives a 10–20 s clip; dedup again mid-VOD and near the end, where lengthening to 20 s pushes IoU from 0.46 to 0.54.
  - A Hypothesis invariant test covers: inside the transcribed window and the VOD, 10–90 s, ≤ ±15 s moves, peak inside, pairwise IoU < 0.5, no exclusion overlap, ≤ 12, ranks 1..n, and the same result for reversed input.
  - Also covered: ASR call windows and count, no ASR without candidates, boundaries, joined tokens, the cap of 12, and no padding.

### Checks
- Backend: 659 tests pass. No web, render or UI change, so no screenshots and no verify-render run.
- Review subagent: no correctness bugs found. Fixed from its findings:
  1. Near-edge T30 tests asserted only loose bounds and used no real boundaries. They now assert exact edges and kinds, and a near-end dedup case was added.
  2. The Hypothesis window check was circular. It now checks against `transcript.windows` and includes exclusions.
  3. The "ASR call order" part had no code or test. Added `transcribe_candidates` and its tests.
  4. Refine ignored the transcript's own windows. It now uses the transcribed window, falling back to the plan when that window's ASR failed.
  5. Exclusions dropped only clips at least half inside a stretch. Now any overlap excludes.
- Review findings kept as built (recorded): length-default priority over the "nearest" boundary, and free lengthening that can cut mid-word (see Spec proposals). "Activity boundary" is read as a speech pause, not as loudness or chat activity.

### Uncertain / not done
- The values 700 ms pause, 150 ms lead and 300 ms tail are my choices; tune them on real VODs in Week 4.
- Raid/BRB/no-content detection does not exist; only the `exclusions` hook does.
- The real transcript (W2-A2) may punctuate differently, and sentence boundaries depend on the backend emitting punctuation.

## 2026-12-05 FIX: failing test after partial W3-F1 commit

### What changed
- HEAD (6789a32, "autobuild: partial work before usage limit") started W3-F1 in `backend/app/generations.py` and removed the `mode_unavailable` guard. That made `test_rejected_requests_create_nothing[b1-mode_unavailable]` fail. Worse, an accepted auto request would queue an `analyze` job, and no stage handles it (`app/analyze_stage.py` doesn't exist), so the worker would fail it with `unknown_stage`.
- Fix: put the auto-mode guard back at the top of `_validate`, with a comment saying W3-F1 removes it once the analyze stage exists. The partial W3-F1 helpers stay in place but can't be reached: `first_job`, `analysis_settings`, `WeightsIn`/override fields, `words_asset_ids()`, and `analysis_revision` on the generation.

### Checks
- Backend: 659 tests pass.
- Review subagent: no defects in manual mode. Notes for W3-F1:
  - The selection now starts with `words_asset_ids: None`, but `pipeline.py` still writes and reads the singular `words_asset_id`. Manual mode still works because both sides use the singular key. W3-F1 must move transcribe/package to the plural key (`generations.words_asset_ids()` reads both).
  - `request_hash` hashes the full body, so the new `overrides` fields (null) change the hash for manual requests that sent `overrides`. Replaying such a request created before 6789a32 with the same Idempotency-Key now gets a 409. This only matters for an existing local DB. Not changed, because hashing with `exclude_none` would change every old hash.
- W3-F1 is still unchecked; the next run should take it, remove the guard, and update the `b1-mode_unavailable` test case.

## 2026-12-05 W3-F1

### What changed
- **Auto mode is live.** The auto-mode guard is removed. A ready VOD queues one `analyze` job per auto generation (`app/analyze_stage.py`, registered in the worker). The steps:
  1. **Signals** from the audio (16 kHz PCM loudness) and the chat asset, cached as a `signals` asset under `derived/{hash}/`. The key covers the audio hash, the chat hash (or a "missing" marker), the duration, the chat lag and the bin/baseline parameters. Weights and threshold are not in the key. Ranking always runs on the stored, rounded JSON, so a cache hit ranks the same as a fresh run.
  2. **Rank** with the generation's weights and threshold. Zero candidates ends the generation `empty`, with no ASR call.
  3. **ASR** on the merged ±60 s candidate windows.
  4. **Select** (W3-S3 `select`), then **fan out**. In the success transaction: freeze the selection (`frozen: true`, `words_asset_ids`, and an `analysis` summary), write all ranked candidates (`origin=detected`, unselected ones get `rejection_reason=not_selected`), then one clip and one `package` job per pick.
- **Per-window ASR cache** (`pipeline.transcribe_windows`), shared with manual mode. Each merged window is its own `words` asset, keyed by audio hash + window + transcriber identity. Cached windows are reused, and ASR runs once, on the rest only. Details:
  - The audio hash is checked before ASR.
  - Any part of a window that ASR didn't cover is recorded as a failed window, so it is never cached as complete.
  - `WORDS_SCHEMA_VERSION` is now 2. The transcribe stage writes `words_asset_ids`; the package stage merges them and still reads old `words_asset_id` selections.
- **Fan-out is idempotent (T31).** A run that finds the selection already frozen, at start or inside the commit, queues nothing new and writes no rows. Clip and candidate IDs are derived from generation + moment, and `UNIQUE(generation_id, candidate_id)` plus the package `run_key` back that up.
- **Outcomes (T32).** Clip-derived states are unchanged. In addition:
  - `generations.end_analysis` marks a generation with no frozen selection `failed`, or `cancelled`, when its analyze job fails, is interrupted or is cancelled. This includes a pending job cancelled through `jobs.request_cancel`.
  - A retry sets the generation back to `running`.
  - A generation cancelled during analysis fans out nothing. Cancel is checked at start, before ASR, and inside the commit.
- Orphan `signals_ast_*.json` files are cleaned up at worker start.

### Tests (700 backend tests pass)
- `tests/unit/test_generation_state.py`: the T32 state matrix.
- `tests/unit/test_asr_windows.py`: per-window split and merge, and partial coverage.
- `tests/integration/test_auto_pipeline.py` runs on a synthetic 180 s VOD (pink noise with an audio burst, plus a chat burst; `tests/fakes.synthetic_vod`, `FakeChat`) and covers:
  - completed end to end: 2 ranked clips exported, ASR called once on `[(0, 177500)]`;
  - T31: two analyze runs computed before either commits, then a third run through the worker. Result: 2 clips, 2 candidates, 2 package jobs, 1 signals and 1 words asset;
  - partial, failed (no clip renders), empty (threshold 9), and failed (signals decode fails);
  - cancelled before, during and while pending;
  - interrupted then retried;
  - changed audio, which is never transcribed in auto or manual mode;
  - request validation.
- `tests/integration/test_auto_cache.py` (T33) runs on a synthetic 20 min VOD:
  - chat-only weights transcribe the 600 s and 900 s windows; default weights then transcribe only the 300 s window, with signals reused;
  - the same settings again reuse everything and give an identical selection;
  - a chat-lag change recomputes the signals and sends no already-transcribed window to ASR.
- `test_api_generations`: the `mode_unavailable` case is now `intervals_not_allowed`, plus an auto request queues `analyze` once the VOD is ready.
- No render, captions or UI code changed, so I did not run verify-render or take screenshots. The new tests do render real clips through the worker.

### Review subagent
Fixed all five defects it reported:
1. A cancel during analysis still fanned out clips.
2. Cancelling a pending analyze job left the generation `queued`.
3. ASR could be cached under the wrong audio hash.
4. The losing run of a double dispatch still wrote asset rows.
5. A partly covered window was cached as complete.

Not changed:
- **Overlapping merged windows get re-transcribed.** Recorded under Spec proposals.
- **Cache keys** leave out the ffmpeg version and the profile language. The transcriber's identity is expected to carry the model and language once W2-A2 picks a backend.
- **Cached assets can match across VODs** with identical audio bytes.
- **Files published by a failed run** are removed only at the next worker start (same as before).

### Uncertain
- On real VODs the selection depends on W3-S2/S3 tuning, which W3-EVAL measures. The default `NoAsr` means real auto clips have no captions until W2-A2.
- No UI for auto mode yet; that is W3-U1. The API accepts `mode: auto` with optional `overrides.weights`, `chat_lag_ms` and `threshold`.

## 2026-12-05 W3-U1

### What changed
- **Home `/`**:
  - "Generate" (auto) is now the default tab and is enabled. "Clip these timestamps" is the second tab. The tabs use proper tab roles, and arrow keys switch between them.
  - Auto sends `{source_url, permission_confirmed, mode: "auto"}` plus `overrides.profile_id` if a layout is chosen.
  - The URL, layout and permission fields are shared by both tabs. Only the timestamps box is manual-only.
  - Recent generations show the mode ("Auto" or "Timestamps").
  - The UI has no weight or threshold controls; the spec puts settings in `/settings`, which is later work.
- **Gallery `/generations/[id]`**:
  - The new `analyze` stage is labelled "Finding the best moments".
  - Before any clip exists it says clips will appear as they finish.
  - The `empty` outcome says no moment scored above the threshold and nothing was padded.
  - Auto results carry a "Ranked best first." hint.
- **e2e backend (`backend/tests/e2e_server.py`)**:
  - VOD id 2946439768 now routes to a synthetic 180 s VOD (same as `test_auto_pipeline`: audio burst at 8–18 s, chat burst at 112 s). Yt-dlp and chat are faked and routed by video id. Every other id still gets the facecam fixture.
  - The VOD is built in a scratch folder and renamed into place. Its folder name carries the settings.
  - `fake_stages` takes an optional `yt=`.
- **Tests**:
  - New `web/e2e/auto-flow.spec.ts` = **T34**. It covers:
    - client errors with nothing sent;
    - switching tabs, which keeps the URL;
    - exactly one POST, with mode auto and no intervals;
    - Completed with 2 of 2 ready, cards `#1 · 0:00–0:20` then `#2 · 1:27.5–1:57.5`;
    - both downloads return 200 `video/mp4` with `ftyp`, plus a browser download;
    - no approve button, no `/clips/` visit, and the home row shows "Auto · 2/2 clips".
  - T23 now clicks the timestamps tab first. Its "Nothing yet." check was dropped because T34 runs first on the shared server.

### Checks
- 700 backend tests pass. `npm run typecheck` is clean. All 18 Playwright tests pass.
- Screenshots I looked at:
  - `tmp/screens/w3u1-home-auto-{desktop,phone}.png`
  - `tmp/screens/w3u1-gallery-progress-desktop.png`
  - `tmp/screens/w3u1-gallery-done-{desktop,phone}.png`
  - `tmp/screens/w3u1-home-recent-desktop.png`
  - `tmp/screens/w2u1-home-errors-desktop.png` (the manual tab)
- Both widths lay out cleanly. In the desktop home shot, the recent list had not loaded yet when it was taken; the phone shot shows it.

### Review subagent
- Fixed: the e2e auto VOD could be reused half-written after an interrupted build. It is now built in a scratch folder and renamed.
- Fixed: the hint said "by audio and chat", which is wrong when chat is unavailable. It now reads "Ranked best first."
- Fixed: T34 sorted the times before checking them. The rank order is now pinned.

### Uncertain
- Only the completed outcome is covered end to end in the browser. The empty, partial and failed messages are only checked in the backend (T32).
- A leftover `tmp/e2e/fixtures/auto_vod/` from the first run of this task is unused and can be deleted.

## 2026-12-05 W2-A2 (ticked 2026-12-07 after you watched the clips: captions fine)

Backend picked by you: whisper.cpp large-v3-turbo on Metal via pywhispercpp 1.5.1 (installs on Python 3.13.5; Metal is built into the wheel).

### Timing check (step 5)
`scripts/experiments/asr_timing_check.py` runs the app's `WhisperCppAsr` the way the app does it: `normalize_words`, then the window-tail rule for a window inside the VOD. It runs on `tmp/asr_bench/sample_a.wav` (120 s). Word starts are compared with `tmp/asr_bench/results/whisperx__large-v3-turbo.json` (forced alignment), using the same token matching as `asr_bench.py compare`. Signed = whisper.cpp minus WhisperX. Two runs gave identical numbers (greedy decoding).

| Run | Words | Warm s (120 s audio) | Matched / WhisperX tokens | WER vs WhisperX | Word-start \|Δ\| median | \|Δ\| p90 | Signed median | ≤100 ms | ≤300 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| DTW on | 165 | 6.9 | 155/164 | 8.5% | 100 ms | **326 ms** | +100 ms (late) | 50% | 87% |
| DTW off | 160 | 6.0 | 156/164 | 4.9% | 304 ms | 1073 ms | −302 ms (early) | 21% | 49% |

- DTW roughly triples timing agreement. Without it, the first word of a segment can start seconds early ("Heinz?" at 0.74 s instead of 8.36 s).
- With DTW, starts lag WhisperX by a fairly steady ~100 ms. Subtracting a fixed offset would probably bring p90 under 300 ms. I did not tune that against the threshold; it is a possible follow-up if you want it.
- WhisperX is itself an estimate, not ground truth.

### What was built (steps 1-4, 6)
- **`app/analysis/asr.py`**:
  - `WhisperCppAsr` loads the model lazily, once, behind a lock, with Metal on and language fixed to `en`. It reads whisper.cpp's per-token data and groups tokens into whole words with `words_from_tokens`: a new word starts at a leading space or a new segment, and bytes are joined before decoding. Output goes through `normalize_words`. Binding errors become `AsrError`. Cancellation uses the abort callback.
  - With DTW (the `LARGE_V3_TURBO` aheads preset, flash attention off), a word starts at its first token's `t_dtw` and ends where the next word starts.
  - `identity()` = backend, model, language, dtw.
  - `CLIPSTUDIO_ASR_DTW=0` turns DTW off.
  - `drop_window_tail` is the 500 ms window-tail rule.
- **`app/pipeline.py`**:
  - `WindowsTranscriber` cuts each window to a 16 kHz mono WAV in the job tmp dir (ffmpeg argv), transcribes it alone, applies the tail rule (except at the VOD end) and moves the words to VOD time. A failed cut or ASR call fails only its window.
  - A cut more than 1 s shorter than its window is a failure. Past the audio end, ffmpeg writes an empty WAV without an error, and T16 caught that being reported as confirmed silence.
  - `Transcriber.transcribe` and `transcribe_windows` now take the VOD `duration_ms`.
  - `default_transcriber()` (whisper.cpp) is the default for both the transcribe and analyze stages, shared so the model loads once.
- **Highlight off by default.** DTW p90 is 326 ms, over the 300 ms rule (docs/SPEC.md Decisions, ASR). The new `captions.style.highlight_words` field: with it off, each 1-3 word line is one white event. The packager writes it from `CLIPSTUDIO_CAPTION_HIGHLIGHT` (default off). Specs without the field keep the highlight, so existing revisions render the same.
- **Tests**: `tests/unit/test_whisper_cpp.py` covers grouping, DTW timing, split UTF-8, guards and the settings. `test_asr.py` covers the tail rule. `tests/integration/test_asr_windows_vod.py` is **T16**: real ffmpeg cuts, VOD-time words inside their window, a per-window failure, the tail at the VOD end, cancel. Caption and packager tests cover the highlight-off events and the setting. Test fakes now pass `NoAsr` explicitly, so no test loads a model. 733 backend tests pass.

### Clip to watch (step 7)
- `tmp/w2a2/clip/video.mp4` is the default, highlight off. `tmp/w2a2/clip_highlight/video.mp4` is the same clip with the highlight on, for judging word timing by eye.
  - Source: VOD 2947333708, W1-X1 section 1, VOD 1:00:20-1:00:50.
  - Built by `tmp/w2a2/render_clip.py`. It runs `WindowsTranscriber` on the full-VOD audio (window 0:59:20-1:01:50), then `package()`, then `render()`.
  - Layout is safe fit, because no profile is confirmed yet (W2-P2).
  - 51 words in the clip. Transcript: `tmp/w2a2/transcript.json`.
- verify-render:
  - Both clips and the three preset fixtures (with captions and hook, highlight off) are h264 + aac, 1080x1920, 30 fps, with frames = s × 30.
  - Flash and beep at 2.000/2.00002 s and 4.500/4.50002 s.
  - Looked at the 10/50/90% frames: `tmp/frames/w2a2_clip*/` and `tmp/frames/w2a2_fx/<preset>/`. No flat bars, the hook is fully visible, captions are readable and clear of the face, and stacked has no gap row.
  - Gaps with no caption are expected: the clip at 27 s (nothing was transcribed from 18.8 to 29.5 s), and the stacked fixture at 5.0 s (its cut).

### Uncertain
- At the end of the clip, "ALL RIGHT." shows for only 160 ms. DTW also gave a zero-length duplicate "All right." just after it. Whisper repetitions like "Tweet is up." ×3 may be real speech or may be invented; check by ear.
- The 1 s short-cut tolerance was not checked against a real ingested VOD (none in `data/`). If Twitch's listed duration runs more than 1 s past the audio, the last window fails with a warning.
- Lines can span a sentence end ("IS UP. TWEET"). This is existing grouping behaviour, not changed here.
- Watched by you 2026-12-07: captions are fine. Ticked.

## 2026-12-07 Caption polish (after W2-A2)

You asked for this after watching the W2-A2 clips.

- **A line never spans two sentences.** A word ending in `.` `?` `!` or `…` ends its line, even when there's a closing quote or bracket after the mark. "IS UP. TWEET" now shows as "IS UP." then "TWEET IS UP.". `3.5` does not break a line.
- **At least 600 ms on screen.** A short line is held, with no word lit, into the gap after it. It never runs past the next line's start. It also stops at the cut that ends its segment, so text never shows over the next shot; you didn't ask for that limit. If the next line starts sooner, or the clip ends, the line is shorter.
- **Spoken-word highlight on by default.** `CLIPSTUDIO_CAPTION_HIGHLIGHT=0` turns it off. The ASR row in SPEC Decisions records that you overrode the 300 ms rule after checking by eye.
- SPEC Captions lists both line rules. In the README, the API command now uses `uv run uvicorn`: on this machine a bare `uvicorn` is Anaconda's.
- **Checks**:
  - 750 backend tests pass.
  - verify-render: the three presets plus the flash/beep fixture with highlight on (`tmp/polish/verify_out/`). All are h264 + aac, 1080x1920, 30 fps, 300 frames. Flash and beep line up at 2.000/2.00002 s and 4.500/4.50002 s.
  - I looked at the 9 frames in `tmp/frames/polish_fx/`.
  - The W2-A2 Lacy clip was re-rendered with the new rules: `tmp/polish/clip/video.mp4`, frames in `tmp/frames/polish_clip/`. 22 lines, none spans a sentence end, none overlaps. Each line under 600 ms runs straight into the next line or into the clip end.
- Not done: a smoke start of the API and worker was denied in this session, so the start commands were not run here.

## W3-EVAL (first pass)

Your verdicts from watching the clips, logged 2026-12-07. W3-EVAL stays unticked; it needs a held-out VOD.

- Generation `gen_02e7f3b8f659288a`, auto mode, state `partial`.
- VOD: Twitch 2949545691 (`vod_92b768cb5e9a3bfc`), 2:55:52.5 long (10,552,469 ms probed audio).
- Clips are numbered by rank. Intervals are the selected (refined) interval in VOD time.

| # | Interval (VOD time) | ms | Length | Score | Verdict |
| ---: | --- | --- | ---: | ---: | --- |
| 1 | 2:53:01.1–2:53:32.5 | 10,381,130–10,412,500 | 31.4 s | 2.79 | interesting |
| 2 | 2:52:46.1–2:53:17.5 | 10,366,130–10,397,500 | 31.4 s | 2.69 | interesting |
| 3 | 2:45:41.8–2:46:13.0 | 9,941,770–9,973,040 | 31.3 s | 2.64 | interesting |
| 4 | 2:52:36.5–2:52:56.9 | 10,356,450–10,376,860 | 20.4 s | 2.44 | interesting |
| 5 | 2:52:12.5–2:52:45.6 | 10,332,500–10,365,580 | 33.1 s | 2.39 | no: Lacy ending the stream |
| 6 | 0:03:22.6–0:03:42.8 | 202,630–222,780 | 20.1 s | 2.36 | no: him reacting to small donations |
| 7 | 2:05:16.6–2:05:41.9 | 7,516,650–7,541,920 | 25.3 s | 2.32 | interesting |
| 8 | 2:34:21.3–2:34:52.3 | 9,261,270–9,292,320 | 31.1 s | 2.31 | no: Lacy ending the stream |
| 9 | 2:32:47.5–2:33:18.5 | 9,167,450–9,198,540 | 31.1 s | 2.22 | interesting |
| 10 | 1:39:12.9–1:39:43.0 | 5,952,890–5,983,020 | 30.1 s | 1.80 | interesting |
| 11 | 0:24:01.2–0:24:28.1 | 1,441,150–1,468,120 | 27.0 s | 1.78 | interesting |
| 12 | 2:55:32.5–2:55:52.5 | 10,532,469–10,552,469 | 20.0 s | 1.75 | failed at the VOD end |

**Precision: 8/12** (clips 1–4, 7, 9–11).

- #12 failed in packaging with `section_short`. The VOD's video stops 387 ms before its audio (video end 10,552,082 ms). This is fixed in commit 4f54b58: such a clip now ends where the video does, with an `end_clamped` warning. #12 has not been retried.

My observations (not your verdicts):
- **Overlap.** Clips 1, 2, 4 and 5 all fall in 2:52:12–2:53:32. #1 and #2 share 16.4 s, and their peaks are 15 s apart. The deduplication let near-duplicates through. Worth a look before the held-out run.
- **The planned W4-X1 rule would remove three of your keepers.** "No candidates starting in the final 5 min" means nothing after 2:50:52.5. On this VOD that drops #1, #2 and #4 (interesting), #5 (outro) and #12, and it keeps #8 (outro, 21 min before the end). The outro window may need to be shorter than 5 min, or found from the stream's content rather than a fixed time.

## 2026-12-07 W4-X1

Outro penalty by content (`app/analysis/select.py`).

- **The rule.** `select()` refines every candidate, then counts sign-off phrases in the words that start inside the refined clip. Matching ignores case and punctuation, needs whole words and counts every occurrence. Tokens joined by ASR are glued back together within each window. A clip with 2 or more ranks below every clip without them. Rank order is kept within each group. The second dedup and the cap of 12 then run in that order, so a demoted clip can fall past the cap; it is not dropped by the rule itself.
- **Settings.** The phrase list comes from `CLIPSTUDIO_SIGNOFF_PHRASES` (comma-separated; empty turns the rule off; unset uses the task's list). The list and the threshold are stored in `selection.analysis.settings`. Each selected clip's JSON gains `signoffs`.
- **Docs.** SPEC "Moment scoring > Select" records the rule and that it was tuned on one VOD. README lists the env var.
- **Tests.** `tests/unit/test_outro.py`, 26 cases: phrase counting, env setting, demotion, one phrase is not enough, order within the outro group, only words inside the clip, the cap, an outro no longer blocking a clean near-duplicate, joined tokens, exclusions with a small cap, rule off. Also an updated JSON-shape test and an analysis-summary check in `test_auto_pipeline.py`. 785 backend tests pass.
- **Re-run on VOD 2949545691** from the cached signals asset and the 10 cached words assets of `gen_02e7f3b8f659288a` (`tmp/w4x1/explore.py`, read-only on the DB, nothing written). **The expected result was not reached.** The ranking is unchanged: clips 1–12 keep ranks 1–12.
  - Sign-off counts: #1 = 1 and #2 = 1 (both "see you guys"); every other clip = 0. Clips 1, 2 and 4 stay, as wanted.
  - Clips 5 and 8 contain none of the listed phrases. #5 says "i'm about to get off it's late i'm exhausted … i will be live tomorrow". #8 says "Might wrap this up, bro. Very, very tired."
  - Other readings of "transcript window" fail too. Each candidate's own ±60 s gives #4 and #5 one hit each ("see you guys" from the neighbouring clip). The merged ASR window spans 2:51:12–2:55:52 and would treat 1, 2, 4, 5 and 12 alike.
  - With four extra phrases ("about to get off", "wrap this up", "very tired", "i'm exhausted"), #5 and #8 drop past the cap. Two new clips take ranks 11–12, and 1, 2, 4 stay. This is fitted to one VOD, so it is a proposal under Spec proposals, not the default.
- **Review** (subagent). Fixed: tokens were joined across window edges; README entry added; tests added for joined tokens, a phrase cut by the clip edge, exclusions and a smaller cap. Kept as built, each recorded in Spec proposals or here:
  - The clip's own words are read as the "transcript window".
  - A demoted clip may fall past the cap.
  - "raid" does not match "raiding" (whole words only; add "raiding" to the list if wanted).
  - Phrases match across sentence punctuation ("thank you. Guys, look" counts), as the SPEC text says.
  - A demoted clip that falls out has the generic `not_selected` reason.
  - The list comes from the worker environment, not from the generation settings, but each run records the list it used.

## 2026-12-07 W4-X2

Chat signal ignores bots and commands (`app/analysis/chat_filter.py`, used by `app/analyze_stage.py`).

- **The rule.** Before binning, the analyze stage drops chat messages from bot accounts and messages whose text (after leading spaces) starts with "!". Bot names match the sender login whole and case-insensitively ("nightbot_fan" is not a bot). A bot's "!" message counts once, as a bot. Default list: nightbot, streamelements, streamlabs, fossabot, moobot. `CLIPSTUDIO_CHAT_BOTS` replaces it (comma-separated; set but empty turns the bot rule off; the "!" rule always applies).
- **Senders.** Chat files had no sender. `ChatMessage` now has `author` (Twitch `commenter.login`, else `displayName`, lowercased; None for deleted accounts). Ingest writes it, and the chat schema is now 2. Messages without a sender are never treated as bots.
- **Cache and summary.** The filter settings are part of the signals cache key, so older signals assets are recomputed once (ASR windows stay cached). `selection.analysis.settings.chat_filter` holds the list. `selection.analysis.chat.messages` holds the counts `{total, kept, bots, commands, no_author, senders_recorded}`, which are stored in the signals file so a cache hit reports them too. README lists the env var.
- **Tests.** `tests/unit/test_chat_filter.py` (19): settings, `is_command`, counting, legacy messages without a sender, malformed messages, the GQL sender parse, and the synthetic donation burst. In that test a StreamElements burst and a "!" flood are both moments without the filter; after it they are gone and a real chat burst stays. `test_auto_pipeline.py::test_w4x2_bot_and_command_bursts_make_no_clip` runs the whole pipeline with a bot burst and a command flood. Without the filter they swamp the real chat moment; with it the picks equal the viewer-only result, with the counts asserted. `test_auto_cache.py`: a changed bot list gives new signals without new ASR calls, and the counts survive a cache hit. Ingest test checks the stored `author`. **806 backend tests pass.**
- **Re-run on VOD 2949545691** (`tmp/w4x2/rerun.py`, read-only). It uses the audio z from the cached signals asset of `gen_02e7f3b8f659288a`, recomputes chat from the cached chat asset with the filter, and selects with the cached words assets. It first checks that the unfiltered chat reproduces the cached chat z exactly, and that the old picks reproduce ranks 1–12. **No clip changes:** clips 1–12 keep ranks 1–12, and scores move by at most 0.01 (#6, the "small donations" clip, 2.36 → 2.35). No ASR window was missing.
  - **Uncertain, and the main gap:** the cached chat (30,118 messages) was downloaded before this change and has **no senders**, so the bot rule could not run on it. Only the "!" rule ran (90 messages dropped: !title, !spam, !watchtime, …). The task names no chat download, so I did not fetch it again. A fresh ingest of the VOD (after removing it, by you) would show what the bot rule does here. There are 169 alert-like texts (Hype Train 8, "gifted" 98, "subscribed" 63), and they may come from a bot.
  - Not verified live: that Twitch's persisted query returns `commenter.login`. If it returns only `displayName`, that is used lowercased, which matches for these bots.
- **Review** (subagent). It found no bugs. Fixed: the chat schema is bumped to 2 and the summary says `senders_recorded`, so an old file isn't mistaken for "no bots". Added the end-to-end test showing messages are actually dropped. Kept: no chat download again (see above).

## 2026-12-07 W4-X3

Near-duplicate rule (`app/analysis/select.py`, read in `app/analyze_stage.py`).

- **The rule.** In the second deduplication, which runs after refinement and the outro penalty, a clip is rejected if it overlaps any clip already selected by more than `max_overlap_ms` (default 5,000 ms). This is in addition to the IoU ≥ 0.5 rule. Exactly 5 s of overlap stays. Only selected clips count, so a rejected clip doesn't block the clips after it, and it frees its slot under the cap of 12. The outro penalty runs first, so when an outro clip overlaps a clean one, the outro clip is the one dropped.
- **Setting.** `CLIPSTUDIO_MAX_OVERLAP_S`, in seconds and ≥ 0. Set but empty turns the rule off. Any other value fails the analyze job with `bad_setting` before signals or ASR run. The value a run used is stored in `selection.analysis.settings.max_overlap_ms`, which is null when the rule is off. README lists the variable.
- **Tests.** `tests/unit/test_near_dup.py` has 32 cases:
  - parsing the setting
  - `overlap_ms`
  - the 2:52:12–2:53:32 stretch from VOD 2949545691, using the stored refined intervals of clips 1, 2, 4 and 5
  - the 5 s boundary on both sides, and gap, touching, 3 s and 12 s overlaps
  - only selected clips count
  - the lower rank is rejected even when it comes earlier in time
  - threshold, off, and 0
  - IoU still applies with the rule off
  - bad arguments
  - overlap measured after refinement: raw candidates that overlap by 10 s snap to one shared sentence break and both stay
  - the cap slot is freed
  - the interaction with the outro rule

  `test_auto_pipeline.py` now also checks that the env value reaches `select()` and is recorded (empty → null, 12.5 → 12,500), and that a bad value fails with no ASR and no signals asset. **841 backend tests pass.**
- **Re-run on VOD 2949545691** (`tmp/w4x3/rerun.py`, read-only on the DB). It uses the cached signals asset and the 10 cached words assets of `gen_02e7f3b8f659288a`; no ASR window was missing. With the rule off, the replay first reproduces ranks 1–12 exactly. **Of clips 1, 2, 4 and 5, clips 1 and 4 survive.**
  - #2 overlaps #1 by 16.4 s and is dropped.
  - #5 overlaps #4 by 9.1 s and is dropped.
  - #4 overlaps #2 by 10.7 s, but #2 is not selected. #4 ends 4.3 s before #1 starts, so it stays.
  - New ranks: 1, 3, 4, 6, 7, 8, 9, 10, 11 and 12 move up. Two new clips fill ranks 11–12: 1:50:01–1:50:34 (score 1.74) and 1:38:17–1:38:47 (1.64). The second ends 25 s before old #10 starts.
  - With a 10 s limit, #5 survives as well; with 0 s, the result is the same as with 5 s.
  - Uncertain: the replay uses the cached signals from before the W4-X2 chat filter. W4-X2 showed that this changes no rank here.
- **Review** (subagent). It found no bugs in the rule. Fixed:
  - The setting was read only after ASR, and a bad value raised a plain `ValueError`. It is now checked up front and fails as `bad_setting`.
  - Added the integration tests that check the setting reaches `select()`.

  Not done: SPEC.md is not edited, because the task didn't ask for it. The rule is recorded under Spec proposals instead.

## 2026-12-07 W4-L1

Face check for streamers without a profile (`app/facecheck.py`, used by `app/layout.py` and `PackageStage` in `app/pipeline.py`).

- **Benchmark first** (`tmp/w4l1/bench.py`, frames and `report.json` in `tmp/w4l1/out/`). Candidates on Python 3.13:
  - OpenCV 5.1 (`opencv-python-headless`) installs, but ships no face model (the Haar cascades are gone).
  - MediaPipe 1.3 installs, but has no `solutions` API, and its tasks API needs a `.tflite` model download.
  - OpenCV 4.14 installs with the Haar cascades.
  - Apple Vision (`pyobjc-framework-Vision` 13.1) installs and needs no model.
  - Results on 2 real sections of VOD vod_92b768cb5e9a3bfc (36 frames) and the facecam fixture (30 frames), at 640 px wide:
    - Haar found a "face" in a clock ornament (x≈0.77) in 9 frames and missed a small face in 4 of 7 frames where Vision found it.
    - Vision had no false positives (confidence 0.58–0.89), and both found nothing in the fixture.
    - Speed: 5–20 ms per frame for Haar, 5–32 ms for Vision.
  - **Chosen: Apple Vision** (`VNDetectFaceRectanglesRequest`), macOS only, added as `pyobjc-framework-vision; sys_platform == 'darwin'`. Elsewhere, or with `CLIPSTUDIO_FACE_CHECK=0`, there is no detector, which means safe fit.
- **The rule.** Only clips with no profile are checked.
  - Sampling: 1 frame per 2 s, 3–30 frames, each at the centre of an equal slot of the clip. One ffmpeg run seeks by VOD time (`offset_ms` + pts, minus the container start, as in the renderer) and writes 640 px PNGs to the job's tmp dir.
  - A frame is a hit when it has exactly one face that is ≥ 15 % of the frame height with confidence ≥ 0.5. Smaller faces and low-confidence faces are ignored.
  - Talking-head needs hits in ≥ 80 % of frames. The crop is the largest 9:16 window (full height on 16:9), centred on the union of all hit faces, and every hit face must sit 5 % of the crop size inside its edges.
  - Anything else gives safe fit with code `face_too_few` or `face_out_of_bounds`, and no crop. A detector error, ffmpeg error, probe error or timeout gives `face_check_failed`, and a missing detector gives `no_detector`. None of these fails the clip; cancellation still stops the job.
- **Stored on the clip:** `clips.layout_json` (migration 0003) holds the preset, code, reason, rects, and the face check's frame times, per-frame faces, hit count and detector identity. The clips API returns it as `layout`. The safe-fit warning text now gives the face check's reason.
- **Tests** (892 backend tests pass):
  - `tests/unit/test_facecheck.py`: sampling counts and positions, seek math, crop size per aspect, the pass cases (stable face, exactly 80 %, small second face, low confidence, edge margin, vertical source), and **T37**: flicker (11 of 15), jumping, drifting wider than the crop (real numbers), two faces, small facecam, no face, face cut by the frame edge or the top. Each T37 case asserts safe fit, no crop and the reason. Also: the Vision box flip, failures, the env switch, and a Hypothesis property test (400 cases over 9 source sizes) that a crop is always valid, 9:16, and holds every hit.
  - `tests/integration/test_face_check.py`: seeking through a section offset, checked by pixel colour where the fixture's facecam moves at 30 s; every sampled frame reaches the detector; real Vision finds no face in the fixture (30 frames). Through the worker: a stable scripted face gives talking-head with the crop in the spec and in `layout`, and renders 1080×1920 / 180 frames; flicker (T37), no detector, the env switch, a detector that cannot start, and a probe failure each give safe fit, not a failed clip.
- **verify-render.** `tmp/verify_render.py` renders all three presets. Each is h264/aac, 1080×1920, 30 fps, 300 frames. The flash frames and beep onsets line up at 2.0 and 4.5 s. Sheets: `tmp/frames/{stacked-facecam,talking-head,safe-fit-blur}/sheet.png`.
  - Face check end to end (`tmp/w4l1/verify.py`), with the real Vision, packager and renderer:
    - Facecam fixture 20–30 s: safe fit, "0 of 5", 300 frames. `tmp/frames/w4l1-fixture/` shows blurred fill, the hook above the strip, and no bars.
    - Real section, 10 s, face visible: **talking-head**, 5 of 5, crop x=0.362. `tmp/frames/w4l1-real_th/{10,50,90}.png` show the face centred and uncut, no bars, the hook fully visible at the top, and captions on the chest below the face.
    - Real 16 s: safe fit, 6 of 8. The 2 misses are real: hands over the face (`tmp/w4l1/verify/real_steady_faces/face_05.png`, `face_07.png`).
    - Real 40 s: safe fit, `face_out_of_bounds`; the streamer moves over 0.38–0.70 of the width. `tmp/frames/w4l1-real_moving/sheet.png`.
- **Review** (subagent). Fixed:
  - A probe error in the face check failed the clip. It now gives safe fit, and there is no probe at all when there is no detector.
  - A Vision start-up error other than ImportError failed the clip. It now means no detector.
  - The Vision bottom-left box flip had no test. It is now a pure function with a unit test.
  - A weak Rect test was replaced by the Hypothesis property test.
  - Added tests for the default-detector path, the env switch, and both fallbacks.
- **Uncertain or not done.**
  - No test runs Vision on a real face, since there is no face image I may commit. The flip was cross-checked by hand: on the same real frame Haar (top-left native) gave y=0.369, h=0.253 and Vision gave y=0.407, h=0.229.
  - Vision results may differ across macOS versions; the request revision is stored, not the OS build.
  - Captions sit at y≈0.70 in talking-head, and a face low in the frame could be covered. The safe-bounds check doesn't look at this (spec silent).
  - The face check doesn't run for draft profiles (see Spec proposals), and Lacy's profile is still a draft (W2-P2).
  - Thresholds were tuned on one stream.

## 2026-12-07 W4-T1
Edge silence trim (`app/edgetrim.py`). `PackageStage` in `app/pipeline.py` calls it before the face check and packaging. The spec segment, the caption offsets, the hook length and the face-check frames all use the trimmed interval.

- **The rule** (also under Spec proposals):
  - The source audio is decoded at each edge: 1.2 s, 16 kHz mono, seeked by VOD time as the renderer does. It is cut into 20 ms frames.
  - A frame is silent at or under -50 dBFS RMS. A frame that can't be read (audio ends early, or the clip starts before the file) counts as sound.
  - Head trim = run of silent frames from the start − 200 ms, capped at 1 s, and stopping 200 ms before any transcript word. The tail is the same, mirrored.
  - Only parts inside a transcribed ASR window are trimmed. Where ASR failed or isn't set up (`NoAsr`), speech is unknown, so nothing is trimmed (`no_transcript`).
  - Trims under 100 ms are dropped, and the result stays ≥ 10 s. A clip under 10 s isn't touched.
  - No audio, a probe or ffmpeg error, a timeout, or any other error gives no trim and never fails the clip. Cancellation still stops the job.
  - The decision (code, head_ms, tail_ms, reason) is stored as `clips.layout_json.edge_trim`, so the API's `layout` shows it.
- **Tests** (913 backend tests pass):
  - `tests/unit/test_edgetrim.py`, T38:
    - 1 s cap per edge; the guard before sound.
    - Words in silent audio are kept, and a word crossing an edge stops the trim.
    - A short bang inside the silence is not cut, and unreadable frames count as sound.
    - Edges without a transcript are not trimmed. Also the 100 ms minimum, the 10 s floor, and the threshold and env switches.
    - Frame levels: -3 dBFS for a full-scale sine, -inf for digital zero, +inf for missing frames.
    - A Hypothesis property test (400 cases, random levels, words and failed windows): ≤ 1 s per edge; the cut plus the guard is all read, silent frames; no word within 200 ms of a cut; every cut inside one transcribed window; length ≥ 10 s.
  - `tests/integration/test_edge_trim.py` uses real ffmpeg on a 40 s file with a tone in [3, 13) and [20, 35) s:
    - 1 s trimmed per edge, and trims stop 200 ms before the tone (±40 ms).
    - Seeking through a section offset; a clip starting before the file gets no head trim; a word in the silence is kept.
    - No audio, a broken file, no transcript, the env switch, and cancellation.
    - Through the worker: [1.0, 14.5) s becomes [2.0, 13.5), with captions rebased, the hook at 11.5 s and the render at 345 frames. A word at 35.6 s in silent audio keeps the second clip's tail. With NoAsr, nothing is trimmed.
- **verify-render.** `tmp/verify_render.py` renders all three presets. Each is h264/aac, 1080×1920, 30 fps, 300 frames, and the flash and beep line up at 2.0 / 4.5 s. Sheets `tmp/frames/{stacked-facecam,talking-head,safe-fit-blur}/sheet.png` look right: no bars, hook and captions in frame, no gap row in stacked. The renderer itself is unchanged.
  - Trimmed clip end to end (`tmp/w4t1/verify.py`): h264/aac, 1080×1920, 30 fps, 345 frames. The tone in the render runs from 1.000 s to 11.000 s, as expected for a clip starting at VOD 2.0 s.
  - Frames `tmp/frames/w4t1-trimmed/{10,50,90}.png` show testsrc timecodes 3.167 / 7.767 / 12.367 s, i.e. VOD 2.0 s + output time. Video and audio are cut together. Captions appear only at output 2–4.4 s, and the safe-fit layout has no bars. Sheet: `tmp/frames/w4t1-trimmed/sheet.png`.
- **Real VOD** (`tmp/w4t1/levels.py`, read-only on data/): the 11 existing clips of vod_92b768cb5e9a3bfc.
  - Refinement already snaps edges to words, so at -50 dBFS (and with no transcript check) only 2 clips would lose 100 and 200 ms at the tail, and none at the head.
  - The streamer's room is near digital silence (clip p10 around -90 dBFS), so -50 is far above the noise floor. A stream with constant music would never trim at this threshold.
- **Review** (subagent): no seek, rule or test defects found. Fixed:
  - Quiet speech under -50 dBFS could be trimmed where ASR had failed. The trim now needs a transcript at the edge.
  - Unexpected error types would have failed the clip. All errors except cancellation now give no trim.
  - Not fixed: the API still shows the selected interval, not the trimmed one (Spec proposals).
- **Uncertain.**
  - The threshold and guard are tuned on synthetic audio and one real VOD.
  - "Action" means sound only.
  - The audio-start offset inside a section (audio vs. container start) is not corrected; the 200 ms guard covers it.

## 2026-12-07 W4-A1
Loudness check. Measuring first showed the old single-pass `loudnorm` failed the target:
- The flash + beep fixture rendered at **−8.8 LUFS**.
- On the 11 real section files of vod_92b768cb5e9a3bfc (read-only), it gave −16.6 to −11.7 LUFS (6 of 11 outside ±1), with true peak up to −0.6 dBTP.

Steady tones were fine (−14.0). The renderer was therefore changed, not just tested.

- **What changed** (`app/renderer.py`):
  - Before the render, audio-only ffmpeg passes (`build_loudness_command`) meter the clip's exact audio with `ebur128`: the same seeks, segment chains, concat and source gain. The video is never decoded.
  - `find_loudness_gain` starts from target − input. Each pass then adds back what the limiter took, up to 5 passes, stopping within 0.2 LU.
  - The render applies `volume=<gain>dB`, resamples to 192 kHz, runs `alimiter` (−2.5 dBFS, 5 ms lookahead, latency compensated, auto-level off), then resamples back to 48 kHz.
  - Audio at or under −70 LUFS (judged without source gain) gets no gain, so silence stays digital silence. The old NaN workaround for loudnorm is gone.
  - The measurement (input, gain, pre-encode level and peak, `on_target`, passes) is written to `command.json` as `loudness`.
  - Cancellation goes through `proc.run` in every pass, and nothing is written before the render.
- **Why the −2.5 dBFS ceiling.** Prototypes (`tmp/w4a1/proto.py`, `proto2.py`) on the real sections, after AAC at 160k:
  - Two-pass `loudnorm` at TP −1: true peak up to −0.6 dBTP. At TP −2: one section dropped to −16.2 LUFS, because dynamic mode loses loudness to its own limiter.
  - Gain + limiter at a −2 dBFS ceiling: −14.0 to −14.2 LUFS, but one section had a true peak of exactly −1.0 dBTP.
  - At −2.5 dBFS that section is −1.7 dBTP, and the others are ≤ −1.8.
  - Metering costs 0.3–1.8 s per clip (1–3 passes).
- **Tests** (939 backend tests pass):
  - `tests/integration/test_loudness.py` renders through `render()` and measures the published MP4 with its own `ebur128` parser:
    - Five fixture cases covering all three presets: bars, flash + beep (twice), the facecam window across the layout change, and a two-segment cut. Each must be −14 ±1 LUFS and ≤ −1 dBTP, and the recorded level must agree with the meter within 0.5.
    - Three synthetic hard sources: a quiet bed with full-scale clicks, a clipped square wave near 0 dBFS, and speech-like bursts.
    - Source gain +12 dB still lands on −14. Source gain −6 dB with normalize off lowers the level by 6 dB, and normalize off otherwise keeps the source level.
    - Silence stays at 0 with no gain recorded.
    - Sync: the flash and beep stay on the same frame, and the beep onset is within 1 ms of a render without the limiter.
  - `tests/unit/test_renderer.py`:
    - The graph text, and that the meter command shares the render's segment chains and audio tail.
    - The `ebur128` summary parser (including −inf).
    - The gain search against a fake meter: one pass, limiter make-up, pass limit with `on_target: false`, silence, and silence with source gain.
- **verify-render** (`tmp/verify_render.py`):
  - All three presets are h264/aac, 1080×1920, 30 fps, 300 frames.
  - Flash at 2.0 / 4.5 s; beep onsets 2.00002 / 4.50002 s.
  - Loudness (`tmp/w4a1/verify_loudness.py`): −14.0 LUFS for all four renders. True peak is −13.1 dBTP on the tone clips and −7.9 dBTP on the sync clip.
  - I looked at the sheets `tmp/frames/{stacked-facecam,talking-head,safe-fit-blur}/sheet.png` and the frames `stacked-facecam/f50.png`, `talking-head/f10.png` and `safe-fit-blur/f90.png`:
    - No flat bars, and the safe-fit blurred fill is there.
    - The hook is fully visible at the top.
    - Captions are in frame and readable.
    - In stacked, the face is on top of the gameplay with no gap row.
  - The picture is unchanged by this task.
- **Review** (subagent). Fixed:
  - The silence check counted source gain, so a turned-down quiet source would skip normalization. It now uses the source's own level.
  - The sync test couldn't see a 5 ms shift. It now compares sample-level against an unlimited render.
  - There was no test that source gain is applied. Added one with normalize off.
  - The recorded numbers are now labelled `pre_encode_*`.
- **Disagreements.**
  - The reviewer wanted a miss beyond ±1 LU to fail the render. I kept publishing and record `on_target: false` instead: losing the whole clip over its audio level seemed worse. See Spec proposals.
  - The metering passes have their own timeout (60 s + clip length each) outside `render(timeout_s)`. Left as is, because the worker passes no render timeout.
- **Uncertain.**
  - The gain has no cap: near-silent clips (−69 LUFS) are boosted to −14 and room noise comes up with them (Spec proposals).
  - A clip whose only sound is shorter than one 400 ms R128 block reads as silence and is left alone.
  - The −2.5 dBFS margin is set from one VOD's audio and one AAC encoder setting (160k). I haven't listened to the limiter on heavily limited real clips (e.g. +14 dB of gain); only the meter readings were checked.

## 2026-12-07 W5-E1

Spec revision API. Commit d59de75.

- **What changed.**
  - New `backend/app/edits.py`, with routes in `app/main.py`:
    - `POST /clips/{id}/specs`: body `{base_revision, spec}`, returns 202 `{clip_id, revision, render_id, job_id}`. The spec is validated first: 422 `invalid_spec` with the field path (e.g. `spec.segments: …`), and nothing is written. The server assigns `revision`.
    - `base_revision` is checked twice: once on read, and once by a conditional `UPDATE clips … WHERE current_revision = :base`, the transaction's first write. Two saves on the same base cannot both win; the loser gets 409 `stale_revision` and nothing is stored. A clip with no spec yet gets 409 `not_packaged`.
    - The new revision queues one final render through the existing `jobs.add_spec_revision`. `ready_render_id` is untouched; `render_stage` promotes only a render of the current revision. So the old video keeps playing, and a failed edit keeps it.
    - Unfinished renders of older revisions are stopped: pending ones are cancelled (`superseded`), running ones get `cancel_requested`. `jobs.fail` no longer schedules an automatic retry for a job asked to stop.
    - `GET /clips/{id}` returns the clip, current spec, the revision list (newest first), the render history with job errors, `ready_render`, `current_render` (newest attempt for the current revision) and `edit_error`.
    - `POST /jobs/{id}/retry` (render and export jobs) re-renders the same revision into a new render row. A render of a superseded revision gets 409. The revision check is the retry's first write.
    - Gallery (`GET /generations/{id}/clips`): `error` now also shows a failed edit's render error beside the still-playing old video. The web card already shows `error` whatever the status, so no web change was needed.
- **Tests** (970 backend tests pass):
  - `tests/integration/test_api_specs.py` (30):
    - T39: stale base → 409 with no new spec, render or job rows, and the same edits save on the new base. A base ahead of current → 409. A save that commits between another request's checks and its write → 409 (injected race).
    - Old render served with Range while the new one is pending.
    - Supersede: pending → cancelled, running → cancel request, and no auto-retry after a transient failure.
    - Revert = old spec copied into a new revision.
    - 422s: invalid spec fields, malformed body (string/bool/0 base, missing or extra fields), another clip's ID, unknown asset, wrong SHA, another VOD's asset, text without a ready font. 404 and `not_packaged`.
    - Retry: the failure is shown, then cleared on retry; 409s for an already-retried job, a pending job, an older revision, other stages and a racing save.
  - `tests/integration/test_spec_edit_render.py` (T40, real ffmpeg renderer + exporter through the `Worker`):
    - Two clips in one generation, both rendered. Edit clip 1 (a trim), and its render fails. Only clip 1 rerendered; its old video still serves the same bytes (206 Range); the error shows in `GET /clips` and the gallery; clip 2 is untouched.
    - A retry that fails again: still the old video.
    - A retry that succeeds: promoted, exported, probed as 45 frames (1.5 s), the old render still served, and the generation back to `completed`.
- **Checks.** No renderer, preset, caption or UI change, so neither verify-render nor screenshots were needed.
- **Review** (subagent): nothing serious. Fixed:
  - A retry could interleave with a save and queue a render of a superseded revision. It now uses the same conditional-UPDATE guard.
  - A running superseded render that then failed transiently would auto-retry. It no longer does.
  - Noted in Spec proposals: `rendering` vs the spec's `queued` on edit, the retry response shape, and edits on a cancelled generation.
- **Uncertain.**
  - The retry race test cannot tell the old code from the new: the save lands before the retry's first read, and the new code has no later gap. The guard holds because of how it is built, not because a test catches it.
  - "Edits kept in the form" (T39) is a front-end behaviour. The API side is checked: nothing is stored and the same body saves on the new base. The form itself comes with W5-E2.
  - An identical spec saved again still makes a new revision and render (no content-hash shortcut).

## 2026-12-07 W5-E2

Editor page `/clips/[id]`. The previous run committed most of it (a638526) before hitting the usage limit. This run checked it, fixed the review's defects and finished it. Code commit b8b4760.

- **What changed.**
  - Web (`web/app/clips/[id]/page.tsx`, `web/lib/specEdit.ts`):
    - **Trim:** start and end in VOD time, by text box or ±0.5 s nudge buttons.
    - **Caption words:** fix a word in place, or clear it to delete. Edits are kept by word index across trims.
    - **Hook text:** at most 40 code points; empty means no hook.
    - **Preset:** stacked, talking head or blurred safe fit. A preset is offered only when its boxes are known, and it is rebuilt as the packager builds it, with its caption and hook anchors.
    - **Revision history with revert:** revert fetches the old spec and saves a copy as a new revision.
    - Trims rebase and clip caption offsets, drop words left with no time, and stretch the hook to the new length.
  - The player keeps playing the ready render while a newer revision renders. A failed render shows its error with a Retry button (`POST /jobs/{id}/retry`).
  - T39 in the form: a 409 keeps every edit. The banner names the new current revision and offers "Save mine as revision N+1" or "Load revision N (drop my edits)".
  - Backend:
    - New `GET /clips/{id}/specs/{revision}`, used by revert.
    - `GET /clips/{id}` now returns `video_range` and a `summary` for each revision.
    - A segment outside the file's probed video frames (± 17 ms) gets 422 `outside_video`.
    - Gallery card times come from the current spec.
  - Gallery cards get an Edit link once the clip has a spec.
- **Tests.** 975 backend tests pass. Web: typecheck is clean, and all 33 Playwright tests pass (unit and e2e).
  - `web/e2e/editor.spec.ts`:
    - Full edit flow on the real backend and renderer:
      - Edits: trim by nudges, one word, a hook with braces, and a preset change.
      - Client-side errors that send nothing.
      - T39: a stale save keeps the edits, then they save on the new base.
      - Revision 3 renders and plays at 5.0 s.
      - Revert copies revision 1 into revision 4 exactly. Revert is held back while the form has unsaved edits.
      - The gallery shows the hook.
    - T40, mocked: the failed render keeps the old video and shows its error; Retry queues a new render, which plays only once ready.
    - An unknown clip shows the not-found page.
  - `web/e2e/specEdit.spec.ts` (14 tests): trims, word rebasing, hook, presets, the 1–90 s check in frames, the half-frame slack, and the multi-segment cases (zero-frame, overlap, segments out of source order).
  - Backend `test_api_specs.py`:
    - Fetching an old revision, and its 404s.
    - `outside_video`, with the slack.
    - `video_range` and the revision summaries.
    - Gallery times after a trim.
  - T32 and T34 now expect clip 1 to start at 0.2 s, since the gallery shows the spec range and packaging's edge-silence trim cuts its first 200 ms.
- **Checks.**
  - Screenshots are in tmp/screens/, at desktop (1280) and phone (390), and I opened and looked at all of them:
    - `w5e2-editor-{desktop,phone}.png`
    - `w5e2-editor-stale-*`
    - `w5e2-editor-rendering-*` (only written when the render is still running at that moment)
    - `w5e2-editor-saved-*`
    - `w5e2-editor-reverted-*`
    - `w5e2-editor-failed-*`
  - The saved frame shows the safe-fit preset, with the hook `Edited {hook}` drawn literally and the edited word `WAIT` in the captions.
  - The reverted frame is back to stacked facecam with "Edit me".
  - On phone, the player stacks above the form and the word list scrolls inside its box.
  - On desktop the player is sticky, so full-page shots taken after scrolling show it lower than the form.
  - No renderer change, so no verify-render run.
- **Review** (subagent). Fixed:
  - The editor had no half-frame slack, while the packager and the server allow 17 ms. A clip packaged a few ms outside the video range could not be saved at all, not even a hook-only edit.
  - A multi-segment trim could produce a zero-frame or overlapping segment, which the server rejects with 422. The editor now refuses it with a message.
  - Found while testing that: a clip whose segments are not in source order failed every save with "end must be after the start". That check now applies only to single-segment clips, and the length hint adds up the segments.
  - Text typed during a save was overwritten when the form reset from the saved spec. The fields are now disabled while saving.
  - The stale banner could name an old revision when a newer poll answer had arrived. It now reads the current revision directly, and its buttons use that revision.
  - Gallery card times showed the selection after a trim (see Spec proposals, W5-E2 (b)).
  - The editor e2e test assumed revision 3 was still rendering. It now takes one snapshot of the render state and accepts either outcome.
  - Not changed: there is no re-fetch when a trim goes past the section, and no crop editing (see Spec proposals, W5-E2 (a) and (c)).
- **Uncertain.**
  - No test catches the save lock (fields disabled while saving). The window is too short to hit reliably in the browser.
  - Multi-segment clips come only from the API today (the packager makes one segment), so the editor's multi-segment paths are covered by unit tests only.
  - The preset list never offers talking head with a stacked profile's 4:3 facecam box, as in packaging. So a streamer with only a stacked profile cannot switch a clip to talking head in the editor.

## 2026-12-07 W5-D1
- **Changed.**
  - New `backend/app/download_all.py`, served at `GET /generations/{id}/download-all`. It streams a stored ZIP (no compression): `manifest.json` first, then `NN_<clip_id>.mp4` for each clip's current ready render (`clips.ready_render_id`), in rank order.
    - No job is created and nothing is written under data/.
    - The zipfile writes into an unseekable sink that is drained in 1 MiB chunks, so memory stays flat.
    - Files are opened during planning, so a file deleted mid-download still streams.
  - The manifest lists each included clip with:
    - render and revision, size, sha256, range, preset, hook
    - title, credit, hashtags, description and warnings
    - `newer_revision` (and `edit_error`, if any) when an edit is rendering or failed and the ZIP holds the older video
  - It also lists omitted clips with a reason (the clip status, `file_missing`, or `no_ready_render`), their warnings, and their error.
  - It returns 404 for an unknown generation and 409 `nothing_ready` when no clip has a usable video.
  - Gallery: a "Download all (N)" button in the status row, shown once any clip has a video.
- **Tests.**
  - `tests/integration/test_download_all.py` (T41):
    - The ZIP holds only current ready renders, all stored. Left out are an older ready render, a failed clip, a queued clip, a missing file, an asset marked missing, a size mismatch, and a "ready" clip with no render.
    - A failed or in-progress edit still ships the prior video.
    - The manifest's warnings and omissions are correct, and no job is created.
    - 404, 409, and chunked streaming with the files closed afterwards.
  - The T23 e2e test now fetches the ZIP through the /api proxy, parses its central directory (6 entries, all method 0), and makes a real browser download named `<generation_id>.zip`.
  - Backend: 978 passed. Web: typecheck ok, unit 26 passed, e2e 33 passed.
- **Checks.**
  - I opened `tmp/screens/w2u1-gallery-done-desktop.png` and `-phone.png`.
    - Desktop: the button sits at the right of the status row.
    - Phone (390): it wraps under the status, with no overflow.
- **Review** (subagent). Fixed:
  - Handle leak if building the manifest raised, and if the client leaves before the stream starts. The response now closes the files in a background task.
  - Omitted clips now carry their error, and a clip marked ready with no usable render gets the reason `no_ready_render`.
  - Added the tests for failed edit, asset state and size mismatch.
  - Not changed: if every ready file is gone, the button still points at a 409 JSON response, and the browser may save it as a file. Fixing that needs a pre-check request; it only happens after files are lost by hand, so I left it.
- **Uncertain.**
  - I could not run the system `unzip`/`zipinfo` (not permitted in this run). The ZIP was checked with Python's `testzip` and the hand-written central-directory parse in e2e only, so macOS Archive Utility on data-descriptor entries is untested.
  - If the client disconnects mid-stream, Starlette may skip the background task; the open files are then closed by garbage collection.
  - Clips with `review_state=rejected` are still included (the spec says review_state never gates rendering; it is silent on download-all).

## 2026-12-07 W5-R1
- **Changed.** This run finished the partial work in commit 976c713 ("autobuild: partial work before usage limit").
  - Backend: the cancel and retry endpoints the spec lists did not exist yet, so the task added them.
    - `POST /generations/{id}/cancel` cancels pending jobs and flags running ones. Ready clips keep their video. The generation reports `running` with stage `cancelling` until a flagged job ends.
    - If a flagged job finishes anyway, its publish wins, but the jobs it queued are cancelled (`Worker._after_cancelled_success`).
    - `POST /generations/{id}/retry` retries the latest failed or interrupted attempts. It skips renders of old revisions and exports of renders that are no longer the clip's video. It re-queues clips that never started. It restarts a generation whose shared VOD ingest failed.
    - `POST /jobs/{id}/retry` now accepts package jobs (per-clip regenerate of a clip that never got a spec). It refuses with 409 in a cancelled generation.
    - New fields: `generation.retryable`, and `clips[].retry` = `{job_id, stage}`.
  - Gallery:
    - "Cancel" (red, asks to confirm) while the generation is active; hidden while cancelling.
    - "Retry failed" when the generation has ended, is not cancelled, and `retryable` is true.
    - "Regenerate" (or "Retry export") on each clip with a retryable job.
    - Action errors appear in an alert, and polling restarts after every action.
- **Tests.**
  - `backend/tests/integration/test_api_gen_control.py`: 18 tests.
  - `web/e2e/gallery-actions.spec.ts`: two mocked-API flows and one real cancel through the /api proxy.
  - Backend: 996 passed. Web: typecheck ok, unit 26 passed, e2e 36 passed.
- **Checks.** I opened these screenshots in tmp/screens/:
  - `w5r1-gallery-running-{desktop,phone}.png`
  - `w5r1-gallery-cancelling-{desktop,phone}.png`
  - `w5r1-gallery-cancelled-desktop.png`
  - `w5r1-gallery-partial-{desktop,phone}.png`

  At phone width the action buttons wrap under the status, with no overflow. Cancelled clips show "No video".
- **Review** (subagent). Fixed:
  - Retry vs cancel race. Python's sqlite3 opens a transaction only at the first write, so a cancel that committed between the retry's check and its insert was undone. Both retries now take the write lock with a guarded `UPDATE generations … WHERE cancel_requested = 0` (`generations.lock_if_not_cancelled`). The test fails without the fix.
  - A duplicate generation retry returned 500; it now returns 409 `wrong_state`.
  - A flagged analysis that failed anyway stored `failed`; it now stores `cancelled`.
  - The Cancel button stayed visible during "cancelling".
  - The real-API e2e test could flake on a reused VOD; it now uses a fresh VOD id per run.
  - Not added: a test that a retried transcribe reuses cached ASR windows. That comes from the existing input-hash cache (T16/T33), not from new code.
- **Uncertain.**
  - Killing the process group and removing partial output on cancel is T43 (W6-C1). This task only sets the flag.
  - "Retry failed" is offered only once the generation has ended. While it is running, the per-clip buttons are the way to retry one item.

## 2026-12-07 W6-C1
- **Changed.** Test only: `backend/tests/integration/test_cancel_mid_render.py` (T43). No app code changed. The cancel path was already in place from W1-J1 and W5-R1: the heartbeat sets the job's cancel event, `proc.run` stops the process group (TERM, then KILL), the renderer removes its partial file, and the worker removes `tmp/{job_id}/`.
- **What T43 does.**
  - Runs a manual generation with two clips through the API and an in-process worker. Network and ASR are faked; ffmpeg, the render stage and the export stage are real.
  - Clip A renders until it is ready.
  - While clip B's ffmpeg is writing `video.partial.mp4`, the test calls `POST /generations/{id}/cancel`.
- **What T43 checks.**
  - B's process group exits within one heartbeat plus 2.5 s.
  - The render stage saw `ffmpeg cancelled`, so ffmpeg was cut short. It was not just the pre-publish check catching the cancel.
  - `tmp/{job_id}` and every `*.partial*` file are gone, and nothing is published under B's clip folder.
  - B's job, render and clip are all `cancelled`, the generation is `cancelled`, and no job is left pending or running.
  - A's render file still downloads with the right SHA-256, a Range request returns 206, and download-all's ZIP holds A's video.
- **Checks.**
  - Backend: 997 passed. The new test passed 3 runs out of 3.
  - Mutation check: with `proc.run`'s cancel check disabled, T43 fails.
  - No render or UI changes, so no verify-render run and no screenshots.
- **Review** (subagent). It found that the first version of the test would still pass if cancel never reached ffmpeg. Two reasons: the pre-publish cancel check marks B cancelled anyway, and `group_alive` was only checked after `proc.run`'s cleanup. Fixed: the test now checks the group dies while the job is still running and records the `Cancelled` message. Also fixed a small race when reading the pgid file. The reviewer found no defect in the cancel path itself.
- **Uncertain.**
  - Stopping new jobs also cancels a ready clip's export if it has not started. In T43 clip A ends ready but never reaches outbox/. Per-clip retry is refused in a cancelled generation (W5-R1), so the only way to get A's video is a download. This follows "stop new jobs", but you may want ready clips' exports to finish.
  - After ffmpeg exits, output validation (ffprobe plus a decode check) does not watch the cancel event. A cancel in that window is honoured at the pre-publish check instead.
  - In production the heartbeat is every 10 s, so a cancel can take up to about 15 s to stop ffmpeg (10 s heartbeat plus 5 s TERM grace).

## 2026-12-07 W6-D1
- **Changed.**
  - `worker._run_stage` maps any `OSError` with ENOSPC/EDQUOT from a stage to `JobError("disk_full", ...)`. It is not transient, so it is never retried automatically. The message says the disk is full, which stage failed, the failing write (path), that nothing was published, and to free space and retry.
  - `proc.says_disk_full(stderr)` recognises "No space left on device" and "Disk quota exceeded". The renderer raises `RenderDiskFull` on it, which the render stage maps to `disk_full`. yt-dlp (`_ytdlp_error`, which now checks this before the transient markers), the section download (previously always transient) and `extract_audio` give `disk_full`.
  - The render stage now checks free space before rendering (docs/SPEC.md "Disk": before ingest or render). The estimate is two copies of the clip at the worst-case 8 Mbps (render plus export copy), plus 16 MB, plus the 5 GB reserve. A shortfall gives `disk_space` before ffmpeg starts. `RenderStage(disk_reserve_bytes=...)` mirrors the ingest stage.
  - Disk-full while cutting ASR windows, or installing the caption font, now fails the job with `disk_full`. Before, the first was cached as an `asr_failed` captionless window and the second showed as `font_missing`.
- **Tests.**
  - `tests/integration/test_disk_full.py` (T44, real ffmpeg, renderer and exporter, through the API and worker). Five cases:
    - ffmpeg ENOSPC mid-render
    - ENOSPC writing the render manifest before publish
    - ENOSPC half way through the export copy
    - ENOSPC on a rerender, which keeps the prior ready render, its asset bytes and its outbox export
    - the pre-render space check fails before ffmpeg runs
  - Each case checks:
    - the code and a clear message
    - exactly one job attempt
    - no `*.partial*` files and no `tmp/{job_id}`
    - nothing published under `clips/` or `outbox/`
    - no ready render or export row
    - the error shows in `GET /generations/{id}`
    - a manual `POST /jobs/{id}/retry` succeeds once space is back
  - `tests/unit/test_disk_full_codes.py` (11 tests) covers the classifiers, yt-dlp, `extract_audio`, `cut_window`, the windows transcriber and the section download.
- **Checks.** Backend: 1013 passed. Before the fix, the T44 cases failed with `render_failed` and `internal`. No change to the render output (error paths and a pre-check only) and no UI change, so no verify-render run and no screenshots.
- **Review** (subagent). Fixed:
  - The section download's disk-full was auto-retried.
  - Disk-full in ASR window cuts became a cached warning.
  - The font install gave the wrong code.
  - Two message assertions always passed; they now check the failing path.
  - There was no rerender case; one was added.
- **Uncertain / not done.**
  - SQLite itself hitting "database or disk is full" at commit is an `OperationalError`, not an `OSError`. The job ends `internal`, or stays `running` if `jobs.fail` cannot commit either. A folder already renamed into place then has no ready row, so it is never served, and the next worker start removes it (`_remove_unrecorded_renders`/`_exports`). It is not removed immediately and not labelled `disk_full`. Needs a decision on how hard to try when the DB cannot write.
  - `proc.run` captures stderr in a temp file in `$TMPDIR`, usually the same volume. On a truly full disk the stderr text may be lost, and ffmpeg's failure would then read `render_failed` with little text. Writes from Python are unaffected, and the pre-render check normally catches low space first.

## 2026-12-07 W6-S1
- **Changed.**
  - `app/security.py`: a pure-ASGI middleware on every request, in this order:
    - Host check. `Host` and every `X-Forwarded-Host` must be `127.0.0.1`, `localhost` or `[::1]`, with an optional numeric port; otherwise 400 `bad_host`. The Next proxy sets `X-Forwarded-Host` to the browser's Host, so a DNS-rebinding page is caught there too.
    - Origin check. `Origin`, if sent, must exactly match an allowed origin. `CLIPSTUDIO_ALLOWED_ORIGINS` sets the list (default `http://127.0.0.1:3000,http://localhost:3000`); `*` is refused at start-up. `Sec-Fetch-Site: cross-site` is refused too. Either gives 403 `bad_origin`. No CORS headers are sent.
    - CSRF check, on POST/PUT/PATCH/DELETE. `X-CSRF-Token` must equal HMAC(per-process secret, session id from the `clipstudio_session` cookie); otherwise 403 `csrf_missing` or `csrf_invalid`.
    - JSON check. A body must be `application/json`, else 415 `json_only`.
    - WebSockets are closed with code 1008.
  - New `GET /session` sets the cookie (HttpOnly, SameSite=Strict, Path=/) and returns the token.
  - `files.resolve_import_path(root, path)` resolves an import path. It rejects:
    - a path outside the root, checked as written first so `..` never probes outside
    - a missing file
    - a symlink that escapes the root
    - anything that is not a regular file (folder, FIFO, device)
    - an empty path or one with a NUL byte
  - Served files were already looked up by ID through `resolve_data_path`.
  - `web/lib/api.ts` fetches the token once, sends it on every mutation, and on a CSRF 403 fetches a new one and retries once (for example after an API restart).
  - `tests/e2e_server.py` gained `--web-origin`; the Playwright config passes `http://127.0.0.1:3100`.
  - README documents the variable, the checks, and curl usage.
- **Tests.**
  - `tests/integration/test_security.py` (T45, 78 cases):
    - bad Host: other hosts, look-alike `127.0.0.1.evil`, LAN and `0.0.0.0`, a bad port, a broken IPv6 literal, an empty Host, TestClient's `testserver`
    - a bad forwarded Host
    - a bad Origin: other host, other scheme or port, a suffix trick, `null`, empty
    - cross-site fetch metadata, including a GET to the frames endpoint
    - a missing CSRF token on all 11 mutation routes, including PUT and DELETE
    - a wrong token, a token from another session, a forged or missing cookie, and a token from before a restart
    - non-JSON bodies
    - no CORS headers, and the WebSocket refusal
    - path traversal: encoded `..` in IDs, `file=../app.db`, a tampered `relative_path` (`../`, absolute, empty), and a symlink in `clips/` pointing outside the data folder (all 410, outside bytes never served)
    - `import_path` is refused, and the `resolve_import_path` rules each have a case
    - each rejection also checks that no row was created
  - New `web/e2e/security.spec.ts`. Through the real Next proxy it checks:
    - a rebound Host gives 400 `bad_host` on `/api/generations` and `/api/session`
    - a foreign Origin gives 403
    - `Sec-Fetch-Site: cross-site` gives 403
    - a POST with no token gives 403 `csrf_missing`
    - a form body gives 415
  - 15 integration test files now build their client with `tests/apiclient.api_client`, which sets a loopback Host and the token. The e2e specs that call the API directly send the token (`e2e/csrf.ts`).
  - `gallery-actions` also checks that a tokenless cancel through the proxy gets 403.
- **Checks.**
  - Backend: 1091 passed.
  - Web: `tsc` clean, Playwright 37 passed.
  - With the middleware disabled, 39 of the T45 cases fail. The rest are the path cases, which existing code already handled, and the allowed-request cases.
  - No render change. The UI looks the same; the only change is the token on saves. I looked at this run's `tmp/screens/w2u2-profile-saved-desktop.png` and `tmp/screens/w2u2-posts-phone.png`: both pages render correctly, and their in-browser saves ("Saved…", "Logged on TikTok.") went through the CSRF path.
- **Review** (subagent). It found no bypass. Fixed:
  - The `import_path` test passed for any path; it now asserts `import_unavailable` and says traversal is covered by the resolver tests.
  - A literal `/../` URL case was normalised away by httpx; it is replaced by encoded cases.
  - WebSockets skipped every check; they are now closed with 1008, and the test asserts that code.
  - A cross-site `<img>` to `/vods/{id}/frames` (no Origin) could run ffmpeg; `Sec-Fetch-Site: cross-site` is now refused.
  - Nothing checked the real proxy's `X-Forwarded-Host`; added the Playwright check.
  - The README now says what happens when the app is opened from an origin not on the list.
- **Uncertain / not done.**
  - `resolve_import_path` is not wired in, because import ingest is not built and POST /generations still refuses `import_path`. When ingest uses it, open the file with `O_NOFOLLOW` and check the open handle with `fstat`, so a symlink swapped in after the check is not followed.
  - New routes and error codes are listed under Spec proposals.
  - Requests from a non-browser local process (curl) can still get a token from `/session`. That process is outside the threat model the spec names.
  - "Bind both servers to 127.0.0.1" was already true: the README command, `next dev/start --hostname 127.0.0.1`, and the e2e server.

## 2026-12-07 W6-R1

- **What changed.** No app code changed. Recovery (lock, `interrupt_running`, orphan group stop, temp cleanup) was already built in W1-J1 and covered by T11 and T12; this task tests it end to end.
  - New `backend/tests/fake_worker.py`: the worker as its own process with the e2e fakes (`python -m tests.fake_worker --data-dir … --fixtures-dir …`). It runs the same `Worker` loop as `app.worker`.
  - `tests/e2e_server.py` now runs the worker as a child process and starts a new one when it exits (0.5 s pause). After 5 exits within 5 s of starting, it gives up so a broken setup fails loudly. On shutdown it sends SIGTERM, then SIGKILL after 60 s. Before this, the worker ran as a thread in the server process.
  - Gallery: a step whose error code is `interrupted` now reads "Rendering clips was interrupted: the worker stopped during this step. Retry runs it again." instead of "… failed: worker stopped while running". The clip badge is still "Failed", because the spec's clip states have no interrupted. This uses a new `failureLine` in `web/lib/status.ts`, and the clip error has `data-testid="clip-error"` with a `data-code` attribute.
- **Tests.**
  - `tests/integration/test_restart_recovery.py`: a manual generation with 2 clips (A 2 s, B 52 s) runs through the real API and a real worker process. Once A is ready and B's ffmpeg is writing, the worker gets SIGKILL. The test then checks:
    - Before the restart: B's job is still `running`, and `/renders/{B}/file` gives 409. No B video exists and no ready row. A downloads byte-identical. The generation reads `running/render`.
    - After a new worker process starts: B's job is `interrupted`, the orphan ffmpeg group is stopped (it is asserted alive just before the restart), and the temp folder is gone.
    - The generation is `partial`/`done`, with counts 2/1 ready/1 failed. Its one error is `(B's job, render, B, interrupted)`, and `retryable` is true. Clip B is `failed` with `error.code=interrupted` and a per-clip retry.
    - POST retry re-queues only B's render, and the generation ends `completed`. A's render URL and bytes are unchanged. B's jobs are `[interrupted/1, succeeded/2]`, both exports are ready, and the ZIP has 2 videos.
  - `web/e2e/restart.spec.ts` follows the same flow through the real UI and proxy. It finds B's render by its ffmpeg reading this run's VOD, reads the pid from `data/worker.lock`, and sends SIGKILL. It waits for a new live worker pid, then reopens `/generations/{id}` and checks:
    - "Partly done" and "1 of 2 clips ready"
    - A has Download; B shows `data-status=failed` and the interrupted text, with Regenerate and "Retry failed" shown
    - no partial render file is left
  - Clicking "Retry failed" then gives "Completed", "2 of 2 clips ready" and 2 downloads.
- **Checks.**
  - Backend: 1092 passed.
  - Web: `tsc` clean, Playwright 38 passed (twice, including every older spec against the new worker process).
  - Mutation check: with `interrupt_running` disabled, the integration test fails ("restart did not mark B's job interrupted"). The change was reverted, and its failure path left no stray ffmpeg.
  - Screenshots, looked at:
    - `tmp/screens/w6r1-interrupted-desktop.png` and `-phone.png`: Partly done, Retry failed, B shows "No video" and the interrupted line
    - `tmp/screens/w6r1-retried-desktop.png` and `-phone.png`: Completed, both clips playable
    - Layout is fine at both widths.
- **Review** (subagent). Fixed:
  - The orphan-group check could pass if ffmpeg finished on its own. B is now 52 s, and the group is asserted alive right before the restart.
  - The kill now happens straight after detection, before the slower API calls.
  - The `finally` kills B's ffmpeg group and disposes the engine if the test fails early.
  - Playwright matched any partial render. It now matches this VOD's ffmpeg, and accepts Queued or Running at first.
  - The lock-file pid could be read empty mid-rewrite; it now requires a positive, live, different pid.
  - The supervisor could crash-loop silently; it now gives up after 5 quick exits.
  - A self-compared `warning` count was removed.
- **Uncertain.**
  - The Playwright test reads `../tmp/e2e/data` and signals processes, so it only works with the local e2e backend from `playwright.config.ts`. That is the only way the suite runs.
  - The Playwright test reads the ffmpeg command with `ps`. That works on macOS and Linux.

ALL_BLOCKED: 2026-12-07, backend 1092 passed; every task not tagged [needs-human] is done. Left: W2-P2 (confirm Lacy profile rectangles), W2-G (real manual generation on a Lacy VOD), W3-EVAL (compare auto picks with Week 2 picks). None of these can be faked.
