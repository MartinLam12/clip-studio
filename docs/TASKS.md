# Build tasks

The unattended loop takes the first unchecked task that is not marked `[needs-human]`.
Each task names its tests (docs/SPEC.md "Test plan") and the spec sections to read.
Tick a box only when its tests pass and its checks are done.
To unblock a `[needs-human]` task, do what it says, then delete the tag.

## Week 1 · Render core

- [x] W1-F1 Fixture script `scripts/make_fixtures.sh`: colour bars with quadrant markers (10 s), flash + beep (15 s), silent video (30 s), facecam overlay with a mid-clip layout change (60 s). Generated only, nothing committed under data/. Spec: "Test plan > Fixtures".
- [x] W1-R1 Renderer: build the ffmpeg filter graph from a validated ClipSpec for stacked-facecam, talking-head and safe-fit-blur, with 60 to 30 fps conversion. Tests T06, T07. Run the verify-render skill. Spec: "Layout and visual style", "ClipSpec v1". Seek by timestamp; section files start 0–1.5 s late (next keyframe).
- [x] W1-R2 Captions and hook overlay via ASS, same compiler for both. Tests T08, T09. Run the verify-render skill. Spec: "Layout and visual style > Captions / Hook line".
- [x] W1-J1 Database and worker: SQLModel tables from the data model, Alembic migration, jobs claim query, worker loop with lock file, heartbeat, process groups. Tests T10, T11, T12, and finish T03's "no job created" check. Spec: "Data model", "Jobs, storage and caching".
- [x] W1-E1 Export: validation, outbox, manifest, atomic publish. Test T13. Spec: "Jobs, storage and caching > Atomic files".
- [x] W1-X1 Section download experiment, as described in docs/SPEC.md "Architecture > Section download experiment". VODs (finished): https://www.twitch.tv/videos/2947333708 , https://www.twitch.tv/videos/2946439768 , https://www.twitch.tv/videos/2944697080 . Script: `scripts/experiments/section_download.py`. Download only the Audio_Only format and two 70 s sections (1:00:00 and 2:00:00); measure each section's true offset by audio cross-correlation. Write results to docs/PROGRESS.md. No app code changes.
- [x] W1-G Week 1 gate: render one clip per preset from fixtures through the worker (not direct calls), export them, run verify-render. Write the result to docs/PROGRESS.md.

## Week 2 · Manual pipeline

- [x] W2-I1 Ingest: URL allowlist, audio-only download, chat download allowed to fail, disk check. Tests T14, T15. Mock the network in tests. Spec: "Security and rights", "Architecture > Pipeline order".
- [x] W2-A1 ASR benchmark: put ASR behind an interface with a fake adapter for tests. Benchmark candidate local backends that run on this machine on a 2-minute speech sample (time, word timestamps, rough accuracy). Write a recommendation to docs/PROGRESS.md. Do not pick one.
- [x] W2-A2 Choose the ASR backend from the W2-A1 recommendation, then implement windows-only transcription with it. Test T16.
- [x] W2-C1 Word-timed captions from transcript words, highlight colour on the spoken word. Tests T17, T18, T19, using the fake ASR adapter. Run verify-render.
- [x] W2-P1 Streamer profile: frames endpoint, profile table, layout fallback rule. Propose face and gameplay rectangles for Lacy by looking at 3 frames from the W1-X1 sections; save them as a draft profile with `confirmed=false` and frame images in tmp/profile/. Test T21.
- [ ] W2-P2 [needs-human] Look at tmp/profile/ frames and the proposed rectangles; confirm or correct them in the profile page.
- [x] W2-M1 API: POST /generations (manual mode with intervals and hook text), GET generation and clips, render and export file serving with Range. Tests T20, T22. Spec: "API and routes".
- [x] W2-U1 Web: home page with URL box and "Clip these timestamps" form, results gallery with polling, download buttons. Playwright test T23. Take screenshots of each page into tmp/screens/ and look at them.
- [x] W2-U2 Web: profile setup page (drag face and gameplay boxes on 3 frames) and post tracker page. Screenshots into tmp/screens/ and look at them.
- [ ] W2-G [needs-human] Week 2 gate: run a real manual generation on a finished Lacy VOD with 5 timestamps you choose. Watch the clips.

## Week 3 · Auto-detection

- [x] W3-S1 Signals: loudness and chat bins, masking, chat lag shift. Tests T24, T26. Spec: "Moment scoring".
- [x] W3-S2 Fusion with the sqrt(sum w^2) rule, event finding, deduplication. Tests T25, T27, T28, T29.
- [x] W3-S3 Windows-only ASR call order, boundary refinement, selection cap. Test T30.
- [x] W3-F1 Auto mode fan-out, generation outcomes, cache reuse. Tests T31, T32, T33.
- [x] W3-U1 Auto flow end to end in the UI. Playwright test T34. Screenshots into tmp/screens/ and look at them.
- [ ] W3-EVAL [needs-human] Compare auto picks with your Week 2 picks on a held-out VOD.

## Week 4 · Quality (parts that don't need a human)

- [x] W4-X1 Outro penalty by content, not time: if a candidate's transcript window contains 2 or more sign-off phrases (configurable list: "thank you guys", "thanks for watching", "goodnight", "good night", "see you tomorrow", "see you guys", "ending the stream", "end the stream", "love you guys", "peace out", "raid"), rank it below all candidates without them (don't delete it). Unit tests. Then re-run on VOD 2949545691 from cached signals and transcripts and report: clips 5 and 8 should rank lower, and clips 1, 2, 4 should stay. Record the rule in SPEC.md "Moment scoring > Select" and note it was tuned on one VOD.
- [x] W4-X2 Chat signal ignores bots and alerts: exclude messages from a configurable bot-account list (default: Nightbot, StreamElements, Streamlabs, Fossabot, Moobot) and messages that are only commands (starting with "!"). Unit test with a synthetic donation burst; re-run scoring on gen_02e7f3b8f659288a's VOD from cached signals and report which of clips 1-12 change.
- [x] W4-X3 Near-duplicate rule: after refinement, reject a candidate that overlaps any higher-ranked selected clip by more than 5 s (configurable), on top of the IoU rule. Adjacent clips with no or small overlap stay. Unit test with the 2:52:12–2:53:32 stretch from VOD 2949545691; report which of clips 1, 2, 4, 5 survive.
- [ ] W4-L1 Face check for unknown streamers: sample frames per clip (1 per 2 s, 3-30), detect one large stable face with a local detector that installs on our Python 3.13 (benchmark first; if none installs, tag [needs-human] with the options). Talking-head only if the face is in >= 80% of frames and stays inside safe bounds; otherwise safe fit. Store frame times, decision and reason. Test T37. Run verify-render on the facecam fixture.
- [ ] W4-T1 Edge silence trim: at most 1 s per edge, never cutting speech or a loud moment. Test T38.
- [ ] W4-A1 Loudness check: rendered fixture clips measure -14 ±1 LUFS integrated and true peak <= -1 dBTP. Add an integration test.

## Week 5 · Edits and convenience

- [ ] W5-E1 Spec revision API: POST /clips/{id}/specs with base_revision; 409 if stale; a new revision starts a final render; the old ready render stays playable until the new one validates. Tests T39, T40.
- [ ] W5-E2 Editor page /clips/[id]: trim start/end, edit caption words, edit hook text, choose preset, revision history with revert (revert copies an old spec into a new revision). Playwright test; screenshots into tmp/screens/ and look at them.
- [ ] W5-D1 Download all: streamed ZIP of current ready renders plus a manifest listing warnings and omitted clips; a button in the gallery. Test T41.
- [ ] W5-R1 Gallery buttons for per-clip regenerate, generation cancel and retry, wired to the existing APIs. Playwright test; screenshots.

## Week 6 · Reliability

- [ ] W6-C1 Cancel a generation mid-render: the process group exits, partial output is removed, ready clips stay downloadable. Test T43.
- [ ] W6-D1 Injected disk-full: clear error, no partial export and no ready row. Test T44.
- [ ] W6-S1 Local security: Host and Origin checks, CSRF token on mutations, path traversal rejected. Test T45.
- [ ] W6-R1 Restart recovery end to end: kill the worker mid-render, restart, the job shows interrupted, retry succeeds, and reopening the generation in the UI shows the right status. Integration test plus a Playwright check.
