# Build tasks

The unattended loop takes the first unchecked task that is not marked `[needs-human]`.
Each task names its tests (docs/SPEC.md "Test plan") and the spec sections to read.
Tick a box only when its tests pass and its checks are done.
To unblock a `[needs-human]` task, do what it says, then delete the tag.

## Week 1 · Render core

- [x] W1-F1 Fixture script `scripts/make_fixtures.sh`: colour bars with quadrant markers (10 s), flash + beep (15 s), silent video (30 s), facecam overlay with a mid-clip layout change (60 s). Generated only, nothing committed under data/. Spec: "Test plan > Fixtures".
- [x] W1-R1 Renderer: build the ffmpeg filter graph from a validated ClipSpec for stacked-facecam, talking-head and safe-fit-blur, with 60 to 30 fps conversion. Tests T06, T07. Run the verify-render skill. Spec: "Layout and visual style", "ClipSpec v1". Seek by timestamp; section files start 0–1.5 s late (next keyframe).
- [ ] W1-R2 [needs-human] (install an ffmpeg with libass, e.g. `brew install ffmpeg-full`, so `ffmpeg -filters` lists `subtitles`/`ass`; the current one cannot draw or verify captions) Captions and hook overlay via ASS, same compiler for both. Tests T08, T09. Run the verify-render skill. Spec: "Layout and visual style > Captions / Hook line".
- [ ] W1-J1 Database and worker: SQLModel tables from the data model, Alembic migration, jobs claim query, worker loop with lock file, heartbeat, process groups. Tests T10, T11, T12, and finish T03's "no job created" check. Spec: "Data model", "Jobs, storage and caching".
- [ ] W1-E1 Export: validation, outbox, manifest, atomic publish. Test T13. Spec: "Jobs, storage and caching > Atomic files".
- [x] W1-X1 Section download experiment, as described in docs/SPEC.md "Architecture > Section download experiment". VODs (finished): https://www.twitch.tv/videos/2947333708 , https://www.twitch.tv/videos/2946439768 , https://www.twitch.tv/videos/2944697080 . Script: `scripts/experiments/section_download.py`. Download only the Audio_Only format and two 70 s sections (1:00:00 and 2:00:00); measure each section's true offset by audio cross-correlation. Write results to docs/PROGRESS.md. No app code changes.
- [ ] W1-G Week 1 gate: render one clip per preset from fixtures through the worker (not direct calls), export them, run verify-render. Write the result to docs/PROGRESS.md.

## Week 2 · Manual pipeline

- [ ] W2-I1 Ingest: URL allowlist, audio-only download, chat download allowed to fail, disk check. Tests T14, T15. Mock the network in tests. Spec: "Security and rights", "Architecture > Pipeline order".
- [ ] W2-A1 ASR benchmark: put ASR behind an interface with a fake adapter for tests. Benchmark candidate local backends that run on this machine on a 2-minute speech sample (time, word timestamps, rough accuracy). Write a recommendation to docs/PROGRESS.md. Do not pick one.
- [ ] W2-A2 [needs-human] Choose the ASR backend from the W2-A1 recommendation, then implement windows-only transcription with it. Test T16.
- [ ] W2-C1 Word-timed captions from transcript words, highlight colour on the spoken word. Tests T17, T18, T19, using the fake ASR adapter. Run verify-render.
- [ ] W2-P1 Streamer profile: frames endpoint, profile table, layout fallback rule. Propose face and gameplay rectangles for Lacy by looking at 3 frames from the W1-X1 sections; save them as a draft profile with `confirmed=false` and frame images in tmp/profile/. Test T21.
- [ ] W2-P2 [needs-human] Look at tmp/profile/ frames and the proposed rectangles; confirm or correct them in the profile page.
- [ ] W2-M1 API: POST /generations (manual mode with intervals and hook text), GET generation and clips, render and export file serving with Range. Tests T20, T22. Spec: "API and routes".
- [ ] W2-U1 Web: home page with URL box and "Clip these timestamps" form, results gallery with polling, download buttons. Playwright test T23. Take screenshots of each page into tmp/screens/ and look at them.
- [ ] W2-U2 Web: profile setup page (drag face and gameplay boxes on 3 frames) and post tracker page. Screenshots into tmp/screens/ and look at them.
- [ ] W2-G [needs-human] Week 2 gate: run a real manual generation on a finished Lacy VOD with 5 timestamps you choose. Watch the clips.

## Week 3 · Auto-detection

- [ ] W3-S1 Signals: loudness and chat bins, masking, chat lag shift. Tests T24, T26. Spec: "Moment scoring".
- [ ] W3-S2 Fusion with the sqrt(sum w^2) rule, event finding, deduplication. Tests T25, T27, T28, T29.
- [ ] W3-S3 Windows-only ASR call order, boundary refinement, selection cap. Test T30.
- [ ] W3-F1 Auto mode fan-out, generation outcomes, cache reuse. Tests T31, T32, T33.
- [ ] W3-U1 Auto flow end to end in the UI. Playwright test T34. Screenshots into tmp/screens/ and look at them.
- [ ] W3-EVAL [needs-human] Compare auto picks with your Week 2 picks on a held-out VOD.
