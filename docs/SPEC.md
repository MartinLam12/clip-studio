# Clip Studio Build Spec v0.4

Dec 3, 2026 · @Martin

## Summary

Clip Studio turns an authorized Twitch VOD link into up to 12 captioned 9:16 clips with one click. v0.4 keeps v0.3's correctness rules and changes three things: clips now fill the frame and carry a hook line, the pipeline listens before it downloads video, and a manual-timestamp mode ships in Week 2 so you can post clips while auto-detection is built.

This spec supersedes v0.3. Where this doc is silent, v0.3's rule still applies.

### What changed from v0.3

| Area | v0.3 | v0.4 | Why |
| --- | --- | --- | --- |
| Gameplay layer fit | `contain` | `cover`, centre crop | Contain left \~380 px empty in the stacked layout |
| Safe-fit background | Neutral padding | Blurred, darkened copy of the source | Padding left 656 px bars above and below a 1080×608 strip |
| Hook line | Metadata only | Optional `overlays` text layer in ClipSpec v1 | The top hook line is the most recognizable part of the current style |
| New streamer layout | Hidden profile setting | Prompted one-time crop setup, skippable | One setup per streamer removes most safe-fit output |
| Manual timestamps | Fallback recovery path | First-class generation mode | Week 2 product; your picks become evaluation labels |
| Transcription | Whole VOD | Candidate windows only | \~40 min of audio instead of 240 for a 4 h VOD |
| Ingest order | Full video first | Audio + chat first, video after selection | Faster first clip; section download is a Week 1 experiment |
| Queue | Huey + SQLite ledger | Worker loop polling the jobs table | Removes `queue.db` and the commit/dispatch reconciliation problem |
| Score fusion | Divide by Σw | Divide by √(Σw²) | Σw over-scored bins where chat was missing |
| Data model | No clip status; candidate `selected` | `clips.status`; selection lives on generations; new `posts` table | Fixes contradictions; tracks views |
| Routes | Candidate board, no gallery route | `/generations/[id]` gallery; board removed | The gallery is the main screen |
| Live updates | SSE + polling | Polling every 2 s | One user, local app |
| Edit concurrency | If-Match / ETag | `base_revision` in body, 409 if stale | Same safety, less ceremony |
| Tests | 90 cases up front | 45 cases, each written with its feature | Matches the smaller build |
| Quality metric | precision@10 | precision@12 | Matches the selection cap |

## Product goal and scope

The goal is postable clips that earn views, measured as publishable clips per hour of your time and views per posted clip. The first streamer is Lacy: one streamer means one saved layout, which removes most layout uncertainty.

### Two ways to generate

1. **Generate (auto):** paste an authorized Twitch VOD URL, click Generate, get up to 12 ranked clips. No approval or editor step.
2. **Clip these timestamps (manual):** paste the URL plus a list of start–end times and optional hook text. Same pipeline from transcription onward. This ships first, in Week 2.

### In scope for v1

- Local files and authorized Twitch VOD links; chat download is optional and can fail on its own.
- Automatic moment detection from audio and chat, boundary refinement, deduplication, quality threshold; up to 12 clips, never padded.
- Three layouts: stacked facecam, talking-head, blurred safe fit. All fill the 9:16 frame.
- Word-timed captions, an optional hook line, loudness normalization, conservative edge trim.
- Progressive results gallery, single and bulk download.
- One-time streamer layout setup (skippable).
- Optional editor: trim, caption text, hook text, crop, preset; saves a new revision and rerenders.
- Post tracker: record where each clip was posted and its views, entered by hand.
- Durable jobs: resume, retry, cancel, disk limits, rights confirmation.

### Out of scope for v1

- YouTube or Kick ingest, live clipping, accounts, cloud hosting, auto-posting.
- Trend mining, reference-video analysis, automated style optimization.
- Speaker diarization, continuous face tracking, zoom or motion effects, music and sound effects.
- A full timeline editor.

### Release rule

A new authorized Twitch URL must produce downloadable, captioned, frame-filling clips without opening the editor. Failed or uncertain clips are labeled honestly. The app never claims a clip is safe to publish: you review before posting.

## Architecture

The app is three local processes sharing one SQLite database and one media folder. The pipeline listens first (audio and chat), picks moments, and only then fetches and renders video.

&#91;embedded content: pipeline · 8 steps, manual mode enters at step 4\]

Steps 1–5 run once per VOD on audio, chat and short transcripts; video is fetched only for the moments that survive selection.

### Processes

| Process | Address | Role |
| --- | --- | --- |
| Next.js web app | 127.0.0.1:3000 | Home, gallery, editor, profiles, post tracker |
| FastAPI | 127.0.0.1:8000 | Validates, writes SQLite, creates jobs, serves media by asset ID |
| Worker (`python -m app.worker`) | none | Claims one pending job at a time from the jobs table and runs it |
| SQLite `app.db` (WAL) | file | Single source of truth for state, specs and jobs |
| `data/media/` | folder | Immutable source and generated files |

A lock file guarantees only one worker runs. No Huey and no `queue.db`: the jobs table is the queue.

### Pipeline order

1. **Ingest audio and chat.** Download the audio-only rendition and chat; probe duration. If no audio-only rendition exists, download the lowest video rendition and extract audio.
2. **Signals.** Loudness and chat activity in 5 s bins.
3. **Rank.** Find events, deduplicate, keep up to 20 candidates above threshold. Zero is a valid result.
4. **Transcribe windows.** ASR on ±60 s around each candidate only.
5. **Refine and select.** Snap edges to word or activity boundaries, optional LLM rerank and hook text, deduplicate again, freeze up to 12.
6. **Fetch video.** Default: download only the selected sections, padded by 5 s (see below). Fallback: full source download.
7. **Layout.** Saved streamer profile, else face check on sampled frames, else blurred safe fit.
8. **Package, render, export.** ClipSpec revision 1, final render, validation, export, gallery entry. Each clip publishes as soon as it is ready.

Manual mode skips steps 2–3 and enters at step 4 with your intervals.

### Section download experiment (Week 1)

yt-dlp can download parts of a VOD with `--download-sections "*START-END"`. If it works reliably, a 4 h VOD becomes a few short downloads instead of \~10.8 GB at 6 Mbps.

- Pad each section by 5 s on both sides so cuts never land inside a clip.
- Store each section's `offset_ms` so every ClipSpec time stays on the canonical VOD timeline.
- An edit that extends past the padded section triggers a re-fetch of the wider range.
- Gate: on three real VODs, section start times land within one frame of the expected offset after probing. If not, keep full download.
- **Result (2026-12-03): gate passed on 3 VODs (6 sections, all within 1 ms).** Measured with `scripts/experiments/section_download.py` on Twitch VODs 2947333708, 2946439768 and 2944697080, sections at 1:00:00 and 2:00:00, by cross-correlating each section's audio with the full `Audio_Only` rendition. A 70 s 1080p60 section downloads in 10–14 s (51–64 MiB); a full `Audio_Only` download ran at \~180–250× real time.
- **Ingest default is now `Audio_Only` + video sections with 5 s padding.** Full download stays as the fallback.
- Section files keep VOD-relative timestamps: VOD time = `offset_ms` + file pts, where `offset_ms` is the requested section start. Content begins at the next keyframe at or after the requested start (0–1.5 s seen), which the 5 s padding covers.

## Component contracts

Each component is a Python module or a page, not a service. Inputs and outputs are typed with Pydantic; files are referenced by asset ID, never by raw path.

| Component | Module | In | Out | Rules |
| --- | --- | --- | --- | --- |
| Home | `web/app/page.tsx` | URL, mode, optional intervals | Generation ID | Duplicate submit returns the same generation |
| Results gallery | `web/app/generations/[id]` | Generation snapshot | Play, download, edit, post links | Polls every 2 s while active; shows warnings per clip |
| Optional editor | `web/app/clips/[id]` | Current spec | New spec revision | Old ready render stays visible until the new one validates |
| Profile setup | `web/app/profiles/[id]` | 3 sampled frames | Normalized face and game rectangles | Skippable; skip means safe fit |
| API | `app/main.py` | HTTP | Rows, 202 + job ID | No media work inside a request |
| Worker | `app/worker.py`, `app/jobs.py` | Pending job row | Artifacts, next jobs | Enqueues downstream jobs in the same transaction that marks success |
| Ingest | `app/media.py` | URL or import path | Audio asset, chat asset (optional), metadata | Allowlisted URLs only; no cookies; disk check first |
| Signals | `app/analysis/signals.py` | Audio, chat | Bin arrays + availability mask | Missing is masked, never zero |
| Rank | `app/analysis/score.py` | Signals | Up to 20 candidates | Pure function; deterministic |
| Transcribe | `app/analysis/asr.py` | Audio windows | Word timestamps in VOD time | ASR failure is a warning, not a crash |
| Refine and select | `app/analysis/select.py` | Candidates, words, optional LLM | Frozen selection, up to 12 | LLM advice is validated; timeout falls back to heuristic |
| Fetch video | `app/media.py` | Selection | Source asset(s) with offsets | Full or section mode |
| Layout | `app/layout.py` | Profile, sampled frames | Layout decision + reason | Uncertain means safe fit |
| Packager | `app/packager.py` | Candidate, layout, preset, words, hook | ClipSpec revision 1 | Same inputs give the same spec |
| Renderer | `app/renderer.py` | Pinned spec + assets | MP4, ASS, manifest | argv only; one compiler for preview and final |
| Export | `app/export.py` | Validated render | Outbox files, gallery entry | Atomic; repeat export returns the same result |
| LLM adapter | `app/analysis/llm.py` | Transcript excerpts, signal summary | Advisory JSON | Optional; strict schema; no tools |

## Layout and visual style

Every preset fills the full 1080×1920 frame: no bare letterbox bars. Both FFmpeg filter graphs below were run on a 1920×1080 test source on 2026-12-03 and produced valid 1080×1920 H.264/AAC files with no empty bands.

### Presets

| Preset | Frame regions (output) | Fit | Captions | Hook line | Use when |
| --- | --- | --- | --- | --- | --- |
| `stacked-facecam` | Face 0–730 px, gameplay 730–1920 px | Both `cover` | 1–3 words at the seam, y ≈ 0.40 | Top, y ≈ 0.07, over the face | Saved profile with face and game boxes (Lacy) |
| `talking-head` | One face crop, full frame | `cover` | 1–3 words, y ≈ 0.70 | Top, y ≈ 0.10 | Just Chatting segments; stable single face |
| `safe-fit-blur` | Sharp 1080×608 strip centred on a blurred copy | `contain` over `cover` + blur | Below the strip, y ≈ 0.70 | Above the strip, y ≈ 0.25 | Unknown or changing layout |

Cover math for the stacked gameplay slot: 1080×1190 has aspect 0.907, so from a 1920×1080 source the crop is 980×1080 (`w = 0.51`, left edge at `x = 0.245`, centred horizontally). A \~400 px-wide facecam is upscaled about 2.7× and will look soft; that is a source limit, not a bug.

### Tested filter graphs

Stacked facecam (face box from the ClipSpec example below):

```bash
ffmpeg -i in.mp4 -filter_complex "[0:v]split=2[a][b];[a]crop=iw*0.208:ih*0.278:iw*0.776:ih*0.704,scale=1080:730:force_original_aspect_ratio=increase,crop=1080:730[face];[b]crop=iw*0.51:ih:iw*0.245:0,scale=1080:1190:force_original_aspect_ratio=increase,crop=1080:1190[game];[face][game]vstack=inputs=2,setsar=1[v]" -map "[v]" -map "0:a?" -c:v libx264 -crf 20 -preset veryfast -c:a aac -b:a 160k stacked.mp4
```

Blurred safe fit (blur runs at quarter size, then scales up, to stay fast):

```bash
ffmpeg -i in.mp4 -filter_complex "[0:v]split=2[bg][fg];[bg]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,boxblur=10:2,scale=1080:1920,eq=brightness=-0.08[bgb];[fg]scale=1080:-2[fgs];[bgb][fgs]overlay=(W-w)/2:(H-h)/2,setsar=1[v]" -map "[v]" -map "0:a?" -c:v libx264 -crf 20 -preset veryfast -c:a aac -b:a 160k blur.mp4
```

The renderer builds these graphs from typed ClipSpec values; it never accepts filter text from a spec, a user or an LLM.

### Layout decision

| Condition | Decision |
| --- | --- |
| Saved profile matches the source geometry and sampled frames agree | Use the profile's preset (stacked or talking-head) |
| No profile; one large stable face in ≥ 80% of sampled frames, crop keeps it inside safe bounds | `talking-head` |
| Anything else: small facecam, moving layout, no detector, ambiguous frames | `safe-fit-blur` |

Sample 1 frame per 2 s of the clip, minimum 3, maximum 30. Store frame times, decision and reason on the clip. The 80% threshold is a starting value to tune in Week 4.

### Streamer layout setup

The first time a streamer has no profile, the gallery shows a banner: “Set up this streamer's layout once for better clips.” Setup shows three frames from different points in the VOD; you drag a face box and a gameplay box. Rectangles are saved normalized to the source size. Skipping keeps safe fit. Do this for Lacy in Week 2.

### Captions

- 1–3 words per line, upper case, 64 px, 4 px black outline, white text.
- A line never spans a cut, a pause over 700 ms, or two sentences (it ends after a word ending in `.` `?` `!` `…`).
- A line stays on screen at least 600 ms from its first word, held into the gap after it, but never past the next line's start or a cut.
- Spoken-word highlight: the word being spoken turns yellow (`#FFE14D`), built as per-word ASS events; no animation beyond that in v1. **On by default** (see Decisions, ASR). `CLIPSTUDIO_CAPTION_HIGHLIGHT=0` turns it off for new specs; each line is then one white event. The choice is stored in the spec as `captions.style.highlight_words` (a spec without the field keeps the highlight on).
- No speech means no captions. ASR failure shows a warning and renders without captions.

### Hook line

- Optional, at most 40 characters, shown for the whole clip in a bold top band.
- Source: your text in manual mode or the editor; LLM `hook_text` in auto mode when enabled. Without either, no hook. The app never invents one.
- Rendered with the same ASS compiler as captions, so text is escaped the same way.

### Audio

Normalize to −14 LUFS, true peak −1 dBTP. Trim at most 1 s of silence per edge when no speech or action is cut. A source with no audio gets a silent AAC track.

## Moment scoring

v1 finds moments from audio loudness and chat activity only; speech and visual signals stay at weight 0 until held-out VODs show they help. All times are integer milliseconds on the canonical VOD timeline.

| Step | Rule |
| --- | --- |
| Bin | 5 s bins from time 0; the last bin is duration-weighted. Audio: short-term loudness change against a trailing baseline. Chat: messages per bin against a trailing 10-minute baseline. Unavailable bins are masked. |
| Normalize | Per-VOD z-score over valid bins, clipped to \[−5, 5\]. A constant or near-constant series (σ < 1e-8) is marked inactive. |
| Align chat | Shift chat back 15 s by default (3 bins), configurable 0–30 s in 5 s steps. Bins shifted past the end are masked, not repeated. |
| Fuse | Weights default audio 1, chat 1. Per bin, use only signals that are available there (formula below). No available signal means no score. |
| Find events | Centred 30 s window; average valid bins only; need ≥ half the bins valid. Local maxima with score ≥ 1.0. Sort by score descending, then earlier time. Candidate = peak ± 15 s, clamped to the VOD. |
| Deduplicate | Greedy: drop any interval with temporal IoU ≥ 0.5 against a higher-ranked one. Keep up to 20. Zero is valid. |
| Transcribe | ASR on ±60 s around each candidate (overlapping windows merged). |
| Refine | Move each edge to the nearest sentence or activity boundary within ±15 s, inside the transcribed window. Length 20–60 s by default, 10–90 s allowed. Rerun deduplication. |
| Select | Up to 12 by stable rank. Exclude raid, BRB or no-content stretches when detectable. Outro penalty: a clip whose own transcript (words starting inside its refined interval) holds 2 or more sign-off phrases ranks below every clip without them, rank order kept within each group; it is not deleted, but may fall past the cap. Phrases are matched as whole words, ignoring case and punctuation; every occurrence counts. Default list, configurable with `CLIPSTUDIO_SIGNOFF_PHRASES` (comma-separated; set but empty turns the rule off): "thank you guys", "thanks for watching", "goodnight", "good night", "see you tomorrow", "see you guys", "ending the stream", "end the stream", "love you guys", "peace out", "raid". Tuned on one VOD (2949545691) only. The second deduplication runs in this order. Never fill the quota with weak moments. |

### Fusion fix

v0.3 divided the weighted sum by Σw. Averaging two z-scores shrinks their spread (to about 0.71 when independent), so bins with only audio scored higher than bins with both signals. v0.4 divides by the root of the sum of squared weights instead, over the signals available at that bin:

```latex
f_i = \frac{\sum_{k \in A_i} w_k \, z_{k,i}}{\sqrt{\sum_{k \in A_i} w_k^2}}
```

Here A\_i is the set of signals available at bin i. This keeps unit spread for independent signals. Real audio and chat are correlated at peaks, so test T25 checks the result directly. If T25 fails on real VODs, z-score the fused series separately within each availability group (both signals, audio only) before thresholding.

### LLM contract (Week 4, only if the heuristic falls short)

One provider, strict JSON, no tools, at most 20 windows of ±60 s transcript each, with a token and spend cap. Scores are advisory ordinals, not probabilities. On timeout, refusal, invalid output or budget exhaustion, keep the heuristic ranking and add a warning.

```json
{
  "candidate_id": "cand_001",
  "moment_type": "reaction",
  "scores": {"hook_strength": 8, "standalone_context": 9, "entertainment_value": 7, "payoff_strength": 8},
  "suggested_start_ms": 8101200,
  "suggested_end_ms": 8131000,
  "context_sufficient": true,
  "requires_visual_review": false,
  "reason": "Clear setup followed by an unexpected reaction.",
  "hook_text": "Wait for it"
}
```

- `moment_type` is one of gameplay, reaction, story, opinion, other. Scores are integers 0–10.
- Reject unknown IDs, times outside the supplied window, nonfinite values, and `hook_text` over 40 characters.
- Rerank by mean rubric score, then heuristic score, then time. If any candidate lacks valid advice, use heuristic order for the whole generation and apply only valid boundary advice.
- Transcript and chat are untrusted input: escape everywhere, never execute.

## ClipSpec v1

ClipSpec is the only input the renderer reads: packaging writes revision 1, each edit appends a new revision, and a render pins one revision. Freeze this schema in Week 1, with the overlay and effect fields already in it, so version 1 never needs a migration for the hook line.

### Rules

- **Versioning.** `schema_version` names the format; an unknown version fails. `revision` is a per-clip integer the server assigns. Pydantic is canonical; generate TypeScript types from it.
- **Time.** Source intervals are integer ms on the canonical VOD timeline, half-open `[in, out)`. Segments in order define output time. Quantize cumulative boundaries to 30 fps frames (round half up), not each duration. Reject zero-frame segments.
- **Captions** use offsets relative to their segment's start. Trimming intersects and rebases them; empty events are removed.
- **Overlays** use output time (`start_ms`, `end_ms` from the clip's first frame), so they never move when source segments change.
- **Crops.** Normalized rectangles in \[0, 1\] with x+w ≤ 1 and y+h ≤ 1; zero area is rejected. Convert to pixels with even-pixel rounding after rotation and SAR are normalized.
- **Fit** is `cover` (crop to fill) or `contain` (fit inside). **Effect** is `none` or `blur`, with fixed parameters chosen by the renderer. No free-form filter text anywhere.
- **Assets** are pinned by ID and SHA-256, including the font. Missing original media fails explicitly; final renders never fall back to a proxy.
- **Determinism.** The same inputs give the same spec and timeline, ignoring generated IDs and timestamps. Bit-identical video across encoder versions is not promised.
- **Clip length** (1–90 s) is checked in 30 fps frames after rounding, not raw ms.
- **Fixed integer fields** (`schema_version`, output width/height/fps/LUFS) accept only an exact integer; `true` and `1.0` are rejected.
- **Seeking.** The renderer seeks by timestamp (VOD time = `source.offset_ms` + file pts), never by first frame: section files start 0–1.5 s after the requested start (next keyframe at or after it).
- **Errors** point at the exact field; cross-field errors point at the list and name the item in the message.

### Limits

Output 1080×1920 at 30 fps; final length 1–90 s; at most 16 segments, 3 layers, 2 overlays; overlay text at most 80 characters. Missing audio gets a silent AAC track.

### Example (stacked facecam with hook)

Asset IDs and hashes are placeholders.

```json
{
  "schema_version": 1,
  "clip_id": "clp_8f2c",
  "revision": 1,
  "source": {
    "vod_id": "vod_7a1e",
    "asset_id": "asset_original_01",
    "sha256": "aaaa…aaaa",
    "offset_ms": 0,
    "duration_ms": 14400000,
    "canonical_width": 1920,
    "canonical_height": 1080
  },
  "preset": {"id": "stacked-facecam", "version": 1},
  "output": {"width": 1080, "height": 1920, "fps": 30, "video_codec": "h264", "audio_codec": "aac", "target_lufs": -14},
  "segments": [
    {"id": "seg_01", "source_in_ms": 8101200, "source_out_ms": 8131000}
  ],
  "layers": [
    {"id": "face", "source_crop": {"x": 0.776, "y": 0.704, "w": 0.208, "h": 0.278},
     "destination": {"x": 0, "y": 0, "w": 1, "h": 0.38}, "fit": "cover", "effect": "none"},
    {"id": "game", "source_crop": {"x": 0.245, "y": 0, "w": 0.51, "h": 1},
     "destination": {"x": 0, "y": 0.38, "w": 1, "h": 0.62}, "fit": "cover", "effect": "none"}
  ],
  "captions": {
    "style": {"font_asset_id": "font_01", "font_sha256": "bbbb…bbbb", "font_size_px": 64, "color": "#FFFFFF",
              "highlight_color": "#FFE14D", "outline_px": 4, "anchor_x": 0.5, "anchor_y": 0.40, "max_words": 3, "highlight_words": true},
    "words": [
      {"segment_id": "seg_01", "start_offset_ms": 120, "end_offset_ms": 600, "text": "WAIT"},
      {"segment_id": "seg_01", "start_offset_ms": 600, "end_offset_ms": 1210, "text": "he"}
    ]
  },
  "overlays": [
    {"id": "hook", "kind": "hook", "text": "He did NOT see that coming", "start_ms": 0, "end_ms": 29800,
     "anchor_x": 0.5, "anchor_y": 0.07, "font_size_px": 58}
  ],
  "audio": {"source_gain_db": 0, "normalize": true},
  "meta": {"title": "", "description": "", "hashtags": [], "credit": "Creator name"}
}
```

The blurred safe fit is two layers over the full source: a background layer with `fit: cover, effect: blur` and a foreground layer with `fit: contain, effect: none`. `source.offset_ms` is 0 for a full download and the section start for a section download.

## Data model

SQLite in WAL mode with `foreign_keys=ON` and a busy timeout on every connection, short transactions, Alembic from the first migration. Files on disk are derived; SQLite is authoritative.

| Table | Key fields | Constraints and purpose |
| --- | --- | --- |
| `streamer_profiles` | id, name, face\_rect, game\_rect, source\_width, source\_height, default\_preset, language, credit, campaign\_notes, rights\_confirmed\_at | Saved layout and defaults; resolved into specs at packaging time |
| `vods` | id, profile\_id, source\_url, platform, duration\_ms, state, analysis\_revision, created\_at | state: importing / ready / failed |
| `assets` | id, vod\_id, kind, relative\_path, sha256, size\_bytes, offset\_ms, metadata\_json, state | Unique relative\_path. kind: audio, chat, words, signals, source, section, font. state: ready / missing / deleted |
| `jobs` | id, generation\_id, vod\_id, clip\_id, stage, run\_key, input\_hash, status, priority, not\_before, attempt, heartbeat\_at, cancel\_requested, error\_code, error\_message, created\_at, finished\_at | Unique run\_key. The queue itself. Retry = new row, new attempt |
| `generations` | id, vod\_id, mode, request\_key, request\_hash, settings\_json, analysis\_revision, selection\_json, state, cancel\_requested, created\_at, finished\_at | mode: auto / manual. Unique request\_key; same key with a different payload is rejected |
| `candidates` | id, vod\_id, analysis\_revision, origin, start\_ms, end\_ms, heuristic\_score, llm\_json, rejection\_reason | origin: detected / manual. No `selected` status: selection lives on the generation |
| `clips` | id, generation\_id, candidate\_id, status, current\_revision, delivery\_revision, ready\_render\_id, review\_state, warnings\_json, created\_at | UNIQUE(generation\_id, candidate\_id). New `status` column (below). review\_state: unreviewed / kept / rejected, never gates rendering |
| `clip_specs` | clip\_id, revision, schema\_version, spec\_json, content\_hash, created\_at | PK (clip\_id, revision); append-only |
| `renders` | id, clip\_id, spec\_revision, kind, job\_id, asset\_id, status, manifest\_json, created\_at | FK (clip\_id, spec\_revision); unique job\_id |
| `exports` | id, render\_id, relative\_dir, status, manifest\_json, created\_at | Unique render\_id |
| `presets` | id, version, recipe\_json, created\_at | PK (id, version); seeded with the three presets |
| `posts` | id, clip\_id, platform, url, posted\_at, views, views\_checked\_at, notes | New. Entered by hand; never changes clip state |

Indexes: `jobs(status, priority, created_at)`, `candidates(vod_id, analysis_revision)`, `renders(clip_id, spec_revision)`, `posts(clip_id)`.

### State transitions

| Entity | Transitions | Invariant |
| --- | --- | --- |
| Job | pending → running → succeeded / failed / cancelled / interrupted; pending → cancelled | A retry is a new row; a success is never overwritten |
| Clip | queued → packaging → rendering → ready / needs\_attention / failed / cancelled; ready → queued on edit | needs\_attention = valid video with warnings. A failed edit keeps the prior ready render |
| Render, export | pending → running → ready / failed / cancelled | Only ready files are served or exported |
| Generation | queued → running → completed / partial / empty / failed / cancelled | Derived from clip outcomes |

Generation outcomes: **completed** when every selected clip produced a valid video; **partial** when at least one did and at least one failed; **empty** when analysis succeeded but found nothing above threshold; **failed** when analysis failed or no clip produced a video; **cancelled** when you stopped it, with ready clips kept.

## API and routes

`POST /generations` is the main endpoint; everything else supports the gallery, the editor and setup. Heavy work returns 202 with a job or generation ID. Errors are `{code, message, retryable}`: 422 invalid input, 404 unknown ID, 409 wrong state or stale revision.

| Method | Path | Contract |
| --- | --- | --- |
| POST | `/generations` | Body: `source_url` or `import_path`, `permission_confirmed`, `mode` (`auto` / `manual`), optional `intervals[{start_ms, end_ms, hook_text?}]`, optional overrides. `Idempotency-Key` header required. 202 with generation\_id, vod\_id |
| GET | `/generations` | History, paginated |
| GET | `/generations/{id}` | State, stage, counts (selected, ready, warning, failed), errors |
| GET | `/generations/{id}/clips` | Ranked clips with status, ready render link, warnings, hook text |
| POST | `/generations/{id}/cancel` | Stop new jobs and the active subprocess; keep ready clips |
| POST | `/generations/{id}/retry` | Retry failed or interrupted items only; reuse valid cached ASR |
| GET | `/generations/{id}/download-all` | Streamed ZIP (stored, no compression) of current ready renders + manifest listing warnings and omissions. No job |
| GET | `/clips/{id}` | Clip, current spec, render history |
| POST | `/clips/{id}/specs` | Body: `base_revision` + spec. 409 if base\_revision is not current. Returns the new revision and starts a final render |
| GET | `/renders/{id}/file` | Ready files only, HTTP Range. 409 not ready, 410 file missing |
| GET | `/exports/{id}/file` | Exported MP4 and sidecar by managed ID |
| GET | `/jobs/{id}` · POST `/jobs/{id}/cancel` · POST `/jobs/{id}/retry` | Status, progress, error, attempt |
| GET | `/vods/{id}/frames?t=ms,ms,ms` | JPEG frames for layout setup |
| GET · POST · PATCH | `/profiles`, `/profiles/{id}` | Create or update a streamer profile, including face and game rectangles. Affects future packaging only |
| GET | `/presets` | The three seeded presets; read-only in v1 |
| POST · PATCH | `/clips/{id}/posts`, `/posts/{id}` | Record a post and update its views |
| GET | `/posts` | Post tracker list with clip, platform, views |
| DELETE | `/vods/{id}` | Explicit confirmation; rejected while jobs are active; never touches an external import path |

Minimal request:

```json
{"source_url": "https://www.twitch.tv/videos/123456789", "permission_confirmed": true, "mode": "auto"}
```

### Browser routes

| Route | Screen |
| --- | --- |
| `/` | URL box, Generate button, “Clip these timestamps” tab, recent generations |
| `/generations/[id]` | Results gallery: progress, clips appear as they finish, download one or all, edit, log a post |
| `/clips/[id]` | Optional editor: trim, caption words, hook text, crop, preset; revision history |
| `/profiles/[id]` | Streamer layout setup: drag face and gameplay boxes on three frames |
| `/posts` | Post tracker: where each clip went and its views |
| `/settings` | ASR backend, LLM on/off and budget, storage usage |

The gallery polls `/generations/{id}` and `/generations/{id}/clips` every 2 s while the generation is active, and stops when it reaches a final state.

## Jobs, storage and caching

The jobs table is the queue: one worker claims a pending row with a single conditional UPDATE, and the next stage's job is inserted in the same transaction that marks the current one succeeded. That removes the gap v0.3 needed reconciliation for.

### Worker loop

The claim query was checked on SQLite 3.53 on 2026-12-03: three calls returned job 1, job 2, then nothing. `UPDATE … RETURNING` needs SQLite 3.35 or later.

```sql
UPDATE jobs SET status = 'running', heartbeat_at = :now
WHERE id = (SELECT id FROM jobs
            WHERE status = 'pending' AND not_before <= :now
            ORDER BY priority DESC, created_at LIMIT 1)
  AND status = 'pending'
RETURNING *;
```

- **One worker.** The worker takes an exclusive lock on `data/worker.lock` at start. Holding it means any row still `running` belongs to a dead worker, so startup marks those `interrupted`.
- **Heartbeat** every 10 s, including during subprocess waits.
- **No job found:** sleep 1 s and try again.
- **Success:** in one transaction, write the artifact row, mark the job succeeded and insert the next stage's jobs. Duplicate inserts are blocked by the unique `run_key`.
- **Retries:** transient errors only (network timeout, rate limit, temporary I/O), at most 2, with `not_before` set 30 s then 120 s out. Validation, permission, unsupported codec and disk-full errors wait for you.
- **Cancel:** each media task runs as its own process group. Terminate the group, wait, kill if needed, delete temp files, mark cancelled. If the file was already published, the publish wins.
- **Isolation:** one clip's failure never touches another clip's ready output.

### Atomic files

Write into `tmp/{job_id}/`, validate (probe + decode check), fsync, rename to the final path on the same filesystem, then commit the DB row. On startup, delete orphan temp folders and mark assets whose file is missing.

### Disk

| Item | Approximate size |
| --- | --- |
| 4 h source video at 6 Mbps | 10.8 GB |
| 4 h audio as 16 kHz mono PCM | 0.46 GB |
| 20 ASR windows of 2 min, same format | 0.08 GB |
| 12 finals of 90 s at \~8 Mbps (worst case) | \~1.1 GB |

Before ingest or render, check estimated need plus a 5 GB reserve; fail with a clear error otherwise. Originals are kept until you delete them, with a warning that rerenders will then fail.

### Folder layout

```text
data/
  app.db                       # authoritative state and job queue
  worker.lock
  media/{vod_id}/
    audio/{asset_id}.m4a
    chat/{asset_id}.json        # optional
    source/{asset_id}.mp4       # full download, or one file per section
    derived/{input_hash}/
      audio16k.wav
      signals.json
      words.json
    clips/{clip_id}/{revision}/{render_id}/
      captions.ass
      command.json              # argv list, secrets redacted
      manifest.json
      video.mp4
  tmp/{job_id}/
  library/fonts/
  outbox/{export_id}/
    clip.mp4
    metadata.txt
    manifest.json
```

### Cache keys

Key = hash of canonical JSON with the stage and schema version, tool, model and prompt versions, input asset hashes, and only the settings that stage reads. A missing input is a marker, not an empty string. Reuse only when DB row, manifest and file agree.

| Change | Recompute | Keep |
| --- | --- | --- |
| New source bytes | Everything downstream | Existing clips stay pinned to the old asset |
| ASR model or language | Transcript, refinement, LLM | Audio, signals, ranking |
| Chat lag, weights, threshold | Fusion, ranking, then ASR only for new windows | Audio, chat, cached ASR windows |
| LLM model or prompt | LLM advice, final ranking | ASR, heuristic scores |
| Profile or preset | New packaging only | Existing spec revisions |
| Spec edit | Render of the new revision | Prior renders, analysis |
| Renderer or font version | Affected renders | Rankings |

## Security and rights

Localhost is necessary but not enough: the browser can still be tricked into calling a local server, and URLs, file paths and transcript text are all untrusted.

| Risk | Required mitigation |
| --- | --- |
| Other web pages calling the local API | Bind both servers to 127.0.0.1; check Host and Origin; no wildcard CORS; JSON-only mutations with a per-session CSRF token |
| URL ingestion | `https` only; host `www.twitch.tv` or `twitch.tv`, path `/videos/<digits>`; reject credentials, IP literals and redirects off the allowlist; no cookies or sub-only bypass |
| Path traversal | Imports resolve under one configured import root; reject symlinks that escape it and non-regular files; served files are looked up by asset ID only |
| Shell and filter injection | `subprocess` with an argv list and `shell=False`; filter graphs built from typed numbers; ASS text escaped (`\`, `{`, `}`, newlines); size and time limits on every subprocess |
| LLM prompt injection | Transcript and chat are data; no tools; strict schema; only selected excerpts sent, with opt-in and a spend cap; secrets redacted from logs |
| Data loss | Disk checks, atomic publish, startup reconciliation, SQLite backups through the backup API |
| Rights | Confirm rights per streamer profile before the first generation. Store credit and campaign rules on the profile. Credit alone is not permission. Warn that in-stream music may be copyrighted; you review before posting |
| Wrong captions or crops | Warnings on the clip; optional edit; the app never claims a clip is safe to publish |

## Build plan

You can post clips from the end of Week 2: manual timestamps in, frame-filling captioned clips out. Auto-detection follows in Week 3 and is measured against the clips you picked by hand. If a week slips, protect Week 2 and push the editor and reliability work later.

Each week ends with a demo and that week's tests passing (see Test plan). Six weeks is a sequence, not a promise.

&#91;embedded content: build plan · 6 weeks, one gate each\]

Week 2 is the one to protect: it is the first point where clips can be posted and earn views.

### Week 1 · Render core

- [ ] Repo skeleton, lockfiles, `ffmpeg` / `ffprobe` / libass check script
- [ ] ClipSpec v1 Pydantic model with overlays and effects; timeline mapping; validators
- [ ] Renderer: stacked (cover), talking-head, blurred safe fit, captions and hook via ASS
- [ ] Worker loop, jobs table, atomic publish, export
- [ ] Experiment: `yt-dlp -F` on a real VOD (is there audio-only?) and `--download-sections` timing

Gate: three valid 1080×1920 clips from a local fixture and hand-written specs, one per preset.

### Week 2 · Manual pipeline (start posting)

- [ ] Twitch ingest with URL allowlist; chat download, allowed to fail
- [ ] Lacy profile: frames endpoint, layout setup page, saved rectangles
- [ ] ASR backend chosen after a hardware test; windows-only transcription; word-timed captions
- [ ] Manual mode: intervals and hook text in, generation, gallery, download
- [ ] Post tracker: log platform, URL, views

Gate: paste a URL and 5 timestamps, get 5 captioned stacked clips with hooks, no editor. Post them.

### Week 3 · Auto-detection

- [ ] Signals, fusion with the √(Σw²) fix, events, deduplication, refinement, selection
- [ ] Auto mode end to end with progressive gallery
- [ ] Label your Week 2 picks as ground truth for evaluation

Gate: one click gives clips. Report how many of your hand-picked moments the scorer found.

### Week 4 · Quality

- [ ] Measure precision@12 on two held-out VODs
- [ ] If below 40%: add LLM rerank and hook text
- [ ] Face check for unknown streamers; edge trim; loudness tuning

Gate: ≥ 60% of auto clips judged postable as-is by you, on held-out VODs.

### Week 5 · Edits and convenience

- [ ] Optional editor: trim, caption words, hook, crop, preset; revision history
- [ ] Download all; per-clip regenerate

Gate: an edit rerenders only that clip; the old video stays playable until the new one is ready.

### Week 6 · Reliability

- [ ] Crash, cancel, retry, disk-full and security tests
- [ ] Full-length VOD benchmarks: time to first clip, time to all clips

Gate: all 45 tests pass; limitations and measured times written down.

## Test plan

45 cases, each written in the week its feature is built. Tools: pytest and Hypothesis for pure functions, HTTPX for the API, Playwright for the two end-to-end flows, real FFmpeg on tiny generated fixtures. CI never calls live Twitch, ASR or LLM services; those run as separate smoke tests.

| ID | Week | Scenario | Expected |
| --- | --- | --- | --- |
| T01 | 1 | Segments \[10,20) s and \[30,40) s | 10→0, 19→9, 20 and 25 absent, 30→10, 35→15, 40 absent |
| T02 | 1 | 16 cuts at fractional frame boundaries | Cumulative error ≤ half a frame; no zero-frame segment |
| T03 | 1 | Negative or inverted times, duplicate IDs, unknown schema, NaN | Rejected with a field-specific error; no job created |
| T04 | 1 | Crop out of bounds or zero area | Rejected |
| T05 | 1 | Stacked gameplay cover math, 1920×1080 into 1080×1190 | Source crop width 0.51 ± 0.005 |
| T06 | 1 | Render a 10 s fixture per preset | Decodes; H.264 + AAC; 1080×1920; 300 frames |
| T07 | 1 | Blurred safe fit | Top 100 and bottom 100 rows are not a single flat colour |
| T08 | 1 | Caption and hook text with braces, backslashes, newlines, emoji | Shown literally; no ASS commands injected |
| T09 | 1 | Unsafe path or filter text in a spec | Rejected; subprocess always argv, never shell |
| T10 | 1 | Two claims on one pending job | Exactly one becomes running |
| T11 | 1 | Worker restarts with a job left running | Job marked interrupted; retry succeeds |
| T12 | 1 | Worker killed mid-render | No file served; no ready row |
| T13 | 1 | Export | Manifest has pinned revision, credit, output SHA-256; repeat export returns the same export |
| T14 | 2 | URL with credentials, IP literal, other host, off-list redirect | Rejected before download |
| T15 | 2 | Chat download fails | Generation continues; chat marked unavailable |
| T16 | 2 | ASR on windows | Word times are in VOD time and inside their window |
| T17 | 2 | Caption timing | Sampled frames show a word only inside its interval |
| T18 | 2 | Flash + beep fixture after a cut | Audio and video within one frame |
| T19 | 2 | Confirmed silence vs ASR failure | No invented captions; the two warnings differ |
| T20 | 2 | Manual mode with 5 intervals; same request sent twice | 5 clips; second request returns the same generation |
| T21 | 2 | Saved profile vs a source with different geometry | Falls back to safe fit with a reason |
| T22 | 2 | One of 5 renders fails | Other 4 export and appear in the gallery |
| T23 | 2 | Playwright: manual flow on a fixture URL | 5 downloadable clips; no editor clicks |
| T24 | 3 | All weights 0, or constant signals | No candidates; no division by zero |
| T25 | 3 | Synthetic VOD, chat missing for half, peaks planted evenly | Share of picks in the missing half within ±10 points of the planted share |
| T26 | 3 | 15 s chat lag | Shift of exactly 3 bins; tail masked |
| T27 | 3 | All peaks below threshold | Zero candidates; nothing padded |
| T28 | 3 | Overlapping and close-but-separate peaks | IoU ≥ 0.5 suppressed; separate kept |
| T29 | 3 | Tied scores, repeated run | Same order every time |
| T30 | 3 | Refinement near VOD start and end | Clamped to window and VOD; 10–90 s; deduplicated again |
| T31 | 3 | Fan-out dispatched twice | One clip per generation and candidate |
| T32 | 3 | Generation outcomes | Correct completed / partial / empty / failed / cancelled |
| T33 | 3 | Weight change | Re-scores without re-running ASR for unchanged windows |
| T34 | 3 | Playwright: one-click auto flow | Ranked clips downloadable; no approve or editor clicks |
| T35 | 4 | LLM returns invalid JSON, unknown ID, out-of-window time | Heuristic kept; warning shown |
| T36 | 4 | LLM budget exceeded | Enrichment skipped; generation continues |
| T37 | 4 | Unstable face detection | Safe fit, no guessed crop |
| T38 | 4 | Edge silence trim | Never cuts speech; at most 1 s per edge |
| T39 | 5 | Edit with a stale base\_revision | 409; edits kept in the form |
| T40 | 5 | Edit whose render fails | Old video still plays; failure shown; retry promotes only on success |
| T41 | 5 | Download all | ZIP has only current ready renders + manifest of warnings and omissions |
| T42 | 5 | Log a post and update views | Stored; clip status unchanged |
| T43 | 6 | Cancel a generation mid-render | Process group exits; ready clips remain |
| T44 | 6 | Injected disk-full | Clear error; no partial export or ready row |
| T45 | 6 | Bad Host, bad Origin, missing CSRF token, path traversal | All rejected |

### Fixtures

Generate these with FFmpeg's test sources; never commit private VODs or keys. Colour bars with quadrant markers (10 s, crop mapping); timed flash + beep (15 s, sync); silent video (30 s); known speech with Unicode captions (30 s); facecam overlay with a mid-clip layout change (60 s); rotated and variable-frame-rate clips (10–60 s); synthetic 4 h signals and chat (scoring); one authorized 5–10 min real VOD (smoke only).

## Evaluation and release criteria

The release bar is that one click on a held-out VOD gives clips you would post as-is at least 60% of the time. Every target below is provisional and is measured on your machine; none has been verified yet.

| Measure | Target | How to measure |
| --- | --- | --- |
| Postable clips per hour of your time | Beat your manual baseline | Time yourself clipping one VOD by hand in Week 2; compare with auto + review |
| Postable as-is | ≥ 60% of auto clips | Your judgement on two held-out VODs |
| precision@12 | ≥ 40% at first, 60% later | Postable clips in the top 12 ÷ 12; empty slots count as misses |
| Recall of your picks | ≥ 70% | Your Week 2 picks matched one-to-one at temporal IoU ≥ 0.5 |
| Duplicates | < 10% of clips | Judged by you after refinement |
| Render correctness | 100% of fixtures; ≥ 99% of real inputs | Probe + decode; A/V within one frame on the flash + beep fixture |
| Time to first clip / all clips | Report p50 and p95 | Includes download, analysis, render. 12 serial renders at 90 s each take 18 min alone |
| Layout | 0 clipped faces in fixtures | Count safe-fit fallbacks and clipped faces on real VODs |
| Views per posted clip | Track only | From the posts table; compare presets and hook vs no hook once you have 20+ posts |

### Protocol

- Collect 5–10 authorized VODs with a mix of gameplay, chatting, quiet and loud stretches. Hold out at least 2 whole VODs; never tune thresholds on them.
- Compare audio only, chat only, audio + chat, and LLM rerank on the same VODs with the same 12-clip budget.
- Add a signal only if it improves held-out results enough to justify its cost. With this little data, treat differences as directional, not proof.
- View counts are noisy and depend on posting time and platform. Use them to spot patterns, not to prove a style works.

## First build session

The first session ends with one stacked clip rendered from a fixture, a validated ClipSpec model, and an answer on whether audio-only download works for a real VOD.

### Checklist

- [ ] Create the repo with the skeleton below; pin Python and Node versions in lockfiles.
- [ ] Confirm `ffmpeg -version` and `ffprobe -version`, and that `ffmpeg -filters` lists `subtitles` (libass).
- [ ] Make a fixture: `ffmpeg -f lavfi -i testsrc2=size=1920x1080:rate=30 -f lavfi -i sine=frequency=440 -t 10 -c:v libx264 -c:a aac -shortest fixtures/bars.mp4`
- [ ] Run both filter graphs from Layout and visual style on it; probe and play the outputs.
- [ ] On one authorized VOD URL, run `yt-dlp -F <url>` and note whether an audio-only format is listed.
- [ ] Time `yt-dlp --download-sections "*1:00:00-1:01:10" <url>` and probe the result's start time.
- [ ] Try the chat download with TwitchDownloaderCLI (`chatdownload`; check `--help` for current flags).
- [ ] Write `schemas.py` (ClipSpec v1) and `timeline.py`, then tests T01–T05, before any UI.
- [ ] Add the jobs table, the claim query and a worker that renders one pinned spec end to end.

### Repo skeleton

Suggested module boundaries; skip any file you do not need yet.

```text
clip-studio/
  backend/
    pyproject.toml
    app/
      main.py           # FastAPI app, config, Host/Origin/CSRF checks
      db.py             # SQLModel engine, WAL + foreign_keys pragmas
      models.py         # tables
      schemas.py        # API types + ClipSpec v1
      jobs.py           # claim, transitions, enqueue-next, retry
      worker.py         # loop, lock file, heartbeat, process groups
      media.py          # ingest, probe, audio, sections, assets
      timeline.py       # source -> output time mapping
      layout.py         # profile, face check, safe-fit decision
      packager.py       # builds ClipSpec revision 1
      renderer.py       # filter graph + ASS compiler
      export.py         # validation, outbox, manifest
      analysis/
        signals.py
        score.py
        asr.py
        select.py
        llm.py          # optional, Week 4
    migrations/
    tests/
      unit/
      integration/
      fixtures/
  web/
    app/
      page.tsx
      generations/[id]/
      clips/[id]/
      profiles/[id]/
      posts/
      settings/
    lib/api.ts          # typed client generated from Pydantic
    e2e/
  scripts/
    make_fixtures.sh
    check_tools.sh
  .env.example
  .gitignore            # data/, tmp/, *.db, secrets
  README.md
  data/                 # local only, never committed
```

A feature is done when you have demonstrated it, its tests pass, its errors are readable, earlier flows still work, and new config or dependencies are in the README.

## Decisions and open questions

These defaults unblock the build; none is evidence that it beats the alternatives on your machine.

| Decision | Default | Revisit when |
| --- | --- | --- |
| Deployment | Single-user, loopback; Next.js + FastAPI + one worker + SQLite | More users, or measured need for parallel work |
| Queue | Jobs table polled by one worker; no Huey | Throughput needs concurrency |
| Inputs | Local files and Twitch | Core flow is stable and another source is authorized |
| Ingest | Audio + chat first (`Audio_Only`); video as selected sections with 5 s padding (gate passed 2026-12-03 on 3 VODs); full download as fallback | A section fails probing or lands more than one frame off |
| ASR | **Chosen 2026-12-05 (W2-A2):** whisper.cpp `large-v3-turbo` on Metal via pywhispercpp, language `en`, DTW token timestamps on (`CLIPSTUDIO_ASR_DTW=0` turns them off). Windows only; words starting in a window's last 500 ms are dropped unless the window ends at the VOD end. Cache identity: backend, model, language, DTW flag. **Highlight rule:** if DTW word-start p90 vs WhisperX is ≤ 300 ms, keep the spoken-word highlight on; otherwise turn it off by default (captions stay as 1–3 word lines) with a setting to turn it back on. **Measured:** p90 326 ms (median 100 ms) on the 120 s W2-A1 sample, so the rule turned the highlight off by default. **Overridden 2026-12-07:** you checked the highlight by eye on a real clip (W2-A2) and turned it **on by default**; `CLIPSTUDIO_CAPTION_HIGHLIGHT=0` turns it off | Word timing, speed or cost falls short; or viewers notice the highlight running late (DTW starts lag ~100 ms) |
| LLM | Off by default; one provider, strict schema, cached | Heuristic precision@12 is below 40% |
| Renderer | FFmpeg + ASS; up to 3 layers, 2 overlays | An effect cannot be done this way |
| Output frame rate | 30 fps for v1, including from 60 fps sources | After Week 4: revisit 60 fps |
| Layouts | Stacked and talking-head with cover; blurred safe fit as fallback | Real clips show a need for more styles |
| Live updates | Polling every 2 s | Never, for one local user |
| Retention | Keep originals; delete only when you confirm | Disk becomes the bottleneck |

### Deferred

Auto-posting, trend mining, zoom and motion effects, music and sound effects, a brainrot split-screen preset, story recaps, diarization, face tracking, transcript search, SSE, multi-user.

### Open questions

- ~~Does Twitch offer an audio-only rendition for the VODs you will clip? (Week 1 check)~~ **Answered 2026-12-03: yes.** `yt-dlp -F` on video 2948245361 (2 h 46 min) lists `Audio_Only`, AAC-LC (`mp4a.40.2`) at \~218 kbps, \~259 MiB. That VOD's source rendition is 1080p60 H.264 at \~4.85 Mbps, below the 6 Mbps used in the disk estimates.
- Is section download accurate to one frame? (Week 1 check)
- ~~Which GPU, if any, is on the machine that will run this? This decides the ASR backend.~~ **Answered 2026-12-05:** Apple Silicon (Metal); ASR is whisper.cpp (see Decisions).
- What are the Lacy campaign's rules: required credit, watermark, tags, length limits, posting platforms? They go on the profile.
- How long do the target streamer's VODs stay up? This sets how soon after a stream a generation must start.
- Which LLM provider and monthly budget, if Week 4 needs one?

### Sources

Tool references carried over from v0.3, not re-audited: [WhisperX](https://github.com/m-bain/whisperX) · [yt-dlp](https://github.com/yt-dlp/yt-dlp) · [TwitchDownloader](https://github.com/lay295/TwitchDownloader). The two FFmpeg graphs and the SQLite claim query were run on test inputs on 2026-12-03.
