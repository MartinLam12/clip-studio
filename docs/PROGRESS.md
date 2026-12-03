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
