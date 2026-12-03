---
name: verify-render
description: Use after any change to the renderer, a preset, captions or the hook overlay, or when asked to check a clip's output. Renders fixtures, probes them, and requires looking at extracted frames before calling anything fixed.
---

# Verify render

Passing tests is not enough for video. Do every step, in order.

1. Render the fixture clip for each preset: `stacked-facecam`, `talking-head`, `safe-fit-blur`.
   Include captions and a hook line in each spec.
2. Probe each output with ffprobe. Required: h264 video + aac audio, 1080x1920,
   30 fps, frame count = duration in seconds x 30.
3. Extract frames at 10%, 50% and 90% of each clip to `tmp/frames/<preset>/`
   (`ffmpeg -ss <t> -i <clip> -frames:v 1 <file>.png`). Open each PNG with the Read tool and look at it.
   Check and write down, per frame:
   - No flat bars: the whole 1080x1920 frame has picture (blurred fill counts as picture).
   - Captions are inside the frame, readable, not covering the face.
   - The hook line is fully visible at the top, not cut at the edges.
   - In stacked: face region on top, gameplay below, no gap row between them.
4. On the flash + beep fixture, confirm the flash frame and the beep start are within one frame (33 ms).
5. Save a contact sheet: `ffmpeg -i <clip> -vf "fps=1,scale=270:-2,tile=5x2" -frames:v 1 tmp/frames/<preset>/sheet.png`.
6. Report pass or fail per preset, with what you saw in the frames.
   If any check fails, fix the renderer and run this skill again.
   Never mark a render task done without step 3.
