"""Face check for streamers without a profile (docs/SPEC.md "Layout decision", T37).

| No profile; one large stable face in >= 80% of sampled frames, crop keeps it
| inside safe bounds -> talking-head. Anything else (small facecam, moving
| layout, no detector, ambiguous frames) -> safe-fit-blur.

Steps:

1. ``sample_times``: 1 frame per 2 s of the clip, at least 3, at most 30, at
   the centre of equal slots of the clip interval (VOD time).
2. ``grab_frames``: one ffmpeg run seeks to each time (VOD time =
   ``offset_ms`` + file pts, like the renderer) and writes one 640 px wide
   PNG per time into a work dir.
3. A ``FaceDetector`` returns normalized face boxes per frame. The real one is
   Apple Vision (``VNDetectFaceRectanglesRequest`` via pyobjc), chosen in
   W4-L1 over OpenCV's Haar cascade: on real Just Chatting frames Haar kept
   finding a "face" in a clock ornament and missed a small face Vision found.
   MediaPipe 1.3 and OpenCV 5.1 ship no face model in their wheels.
4. ``evaluate`` (pure): a frame is a *hit* when it has exactly one large face
   (height >= ``MIN_FACE_H`` of the frame, confidence >= ``MIN_CONFIDENCE``).
   At least ``MIN_HIT_SHARE`` of the frames must be hits. The crop is a
   fixed 9:16 window (no tracking), centred on the union of all hit faces,
   and every hit face must sit inside it with ``SAFE_MARGIN`` to spare on
   each side. Otherwise: safe fit, and no crop is proposed.

Any failure (no detector, ffmpeg or detector error, timeout) means safe fit
with a reason; it never fails the clip. Cancellation still propagates.
"""

from __future__ import annotations

import math
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from app import proc
from app.schemas import Rect

FRAME_STEP_MS = 2_000
MIN_FRAMES = 3
MAX_FRAMES = 30
FRAME_WIDTH = 640
# Starting values from SPEC (80 %) and W4-L1 measurements: a full-camera face
# on 1080p Just Chatting was 0.21-0.36 of the frame height, a corner facecam
# 0.06-0.10. Tune on real VODs.
MIN_HIT_SHARE = 0.80
MIN_FACE_H = 0.15
MIN_CONFIDENCE = 0.5
SAFE_MARGIN = 0.05  # of the crop's width/height, each side
OUTPUT_ASPECT = 9 / 16
GRAB_TIMEOUT_S = 120.0

ENV_SWITCH = "CLIPSTUDIO_FACE_CHECK"


@dataclass(frozen=True, slots=True)
class Face:
    """Normalized box, origin top-left, in [0, 1]."""
    x: float
    y: float
    w: float
    h: float
    confidence: float = 1.0

    def as_json(self) -> list[float]:
        return [round(self.x, 4), round(self.y, 4), round(self.w, 4), round(self.h, 4), round(self.confidence, 3)]


class FaceDetector(Protocol):
    def identity(self) -> dict[str, Any]: ...

    def detect(self, png: bytes) -> list[Face]: ...


class DetectorUnavailable(RuntimeError):
    pass


class FaceCheckError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class FaceCheck:
    ok: bool
    code: str  # face_check | no_detector | face_check_failed | face_too_few | face_out_of_bounds
    reason: str
    crop: Rect | None = None
    frame_times_ms: tuple[int, ...] = ()
    faces: tuple[tuple[Face, ...], ...] = ()
    hits: int = 0
    detector: dict[str, Any] = field(default_factory=dict)

    def as_json(self) -> dict[str, Any]:
        return {
            "ok": self.ok, "code": self.code, "reason": self.reason,
            "crop": self.crop.model_dump() if self.crop else None,
            "frame_times_ms": list(self.frame_times_ms),
            "faces": [[f.as_json() for f in frame] for frame in self.faces],
            "hits": self.hits, "frames": len(self.frame_times_ms), "detector": self.detector,
        }


# --- sampling -------------------------------------------------------------

def sample_times(start_ms: int, end_ms: int) -> list[int]:
    """1 per 2 s, 3..30 frames, each at the centre of an equal slot of [start, end)."""
    if not 0 <= start_ms < end_ms:
        raise ValueError(f"bad clip interval [{start_ms}, {end_ms})")
    dur = end_ms - start_ms
    n = max(MIN_FRAMES, min(MAX_FRAMES, dur // FRAME_STEP_MS))
    return [start_ms + (dur * (2 * i + 1)) // (2 * n) for i in range(n)]


def seek_seconds(t_ms: int, offset_ms: int, format_start_s: float) -> float:
    """ffmpeg ``-ss`` for VOD time ``t_ms`` in a file whose pts 0 is VOD time ``offset_ms``."""
    return max(0.0, (t_ms - offset_ms) / 1000 - format_start_s)


def grab_frames(video: Path, times_ms: list[int], *, offset_ms: int, format_start_s: float, work_dir: Path,
                cancel: threading.Event | None = None, timeout_s: float = GRAB_TIMEOUT_S) -> list[bytes]:
    """One PNG per time, ``FRAME_WIDTH`` px wide. argv only; the filter holds only fixed numbers."""
    work_dir.mkdir(parents=True, exist_ok=True)
    argv = ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y"]
    for t in times_ms:
        argv += ["-ss", f"{seek_seconds(t, offset_ms, format_start_s):.3f}", "-i", str(video)]
    outs = [work_dir / f"face_{i:02d}.png" for i in range(len(times_ms))]
    for i, out in enumerate(outs):
        argv += ["-map", f"{i}:v:0", "-frames:v", "1", "-vf", f"scale={FRAME_WIDTH}:-2", "-c:v", "png", str(out)]
    res = proc.run(argv, timeout_s=timeout_s, cancel=cancel)
    if res.returncode != 0:
        raise FaceCheckError(f"ffmpeg could not extract frames: {res.stderr.strip()[-300:]}")
    frames = []
    for t, out in zip(times_ms, outs):
        if not out.is_file() or out.stat().st_size == 0:
            raise FaceCheckError(f"no frame at {t} ms")
        frames.append(out.read_bytes())
    return frames


# --- decision -------------------------------------------------------------

def portrait_crop_size(src_w: int, src_h: int) -> tuple[float, float]:
    """Normalized (w, h) of the largest 9:16 window in a ``src_w`` x ``src_h`` frame."""
    if src_w <= 0 or src_h <= 0:
        raise ValueError("source dimensions must be positive")
    aspect = src_w / src_h
    if aspect >= OUTPUT_ASPECT:
        return OUTPUT_ASPECT / aspect, 1.0
    return 1.0, aspect / OUTPUT_ASPECT


def _place(lo: float, hi: float, size: float) -> float:
    """Start of a window of ``size`` in [0, 1] centred on [lo, hi]."""
    return min(max((lo + hi) / 2 - size / 2, 0.0), 1.0 - size)


def _fmt_s(ms: int) -> str:
    return f"{ms / 1000:.1f} s"


def evaluate(frame_times_ms: list[int], faces: list[list[Face]], src_w: int, src_h: int,
             detector: dict[str, Any] | None = None) -> FaceCheck:
    if len(frame_times_ms) != len(faces) or not faces:
        raise ValueError("need one face list per sampled frame")
    times, per_frame = tuple(frame_times_ms), tuple(tuple(f) for f in faces)
    base = dict(frame_times_ms=times, faces=per_frame, detector=dict(detector or {}))
    n = len(faces)
    hits: list[Face] = []
    none = small = several = 0
    for frame in per_frame:
        sure = [f for f in frame if f.confidence >= MIN_CONFIDENCE]
        large = [f for f in sure if f.h >= MIN_FACE_H]
        if len(large) == 1:
            hits.append(large[0])
        elif len(large) > 1:
            several += 1
        elif sure:
            small += 1
        else:
            none += 1
    need = math.ceil(MIN_HIT_SHARE * n - 1e-9)
    if len(hits) < need:
        detail = ", ".join(part for part in (
            f"{none} had no face" if none else "",
            f"{small} only a small face" if small else "",
            f"{several} more than one large face" if several else "") if part)
        return FaceCheck(False, "face_too_few",
                         f"One large face in {len(hits)} of {n} sampled frames, needs {need} "
                         f"({MIN_HIT_SHARE:.0%}); {detail}.", hits=len(hits), **base)

    cw, ch = portrait_crop_size(src_w, src_h)
    x0, x1 = min(f.x for f in hits), max(f.x + f.w for f in hits)
    y0, y1 = min(f.y for f in hits), max(f.y + f.h for f in hits)
    cx, cy = _place(x0, x1, cw), _place(y0, y1, ch)
    mx, my = SAFE_MARGIN * cw, SAFE_MARGIN * ch
    inside = x0 >= cx + mx - 1e-9 and x1 <= cx + cw - mx + 1e-9 and y0 >= cy + my - 1e-9 and y1 <= cy + ch - my + 1e-9
    if not inside:
        return FaceCheck(False, "face_out_of_bounds",
                         f"The face moves over {x0:.2f}-{x1:.2f} of the width and {y0:.2f}-{y1:.2f} of the height; "
                         f"a fixed 9:16 crop ({cw:.2f} x {ch:.2f}) cannot keep it inside safe bounds.",
                         hits=len(hits), **base)
    w, h = math.floor(cw * 10_000) / 10_000, math.floor(ch * 10_000) / 10_000
    crop = Rect(x=min(round(cx, 4), round(1 - w, 4)), y=min(round(cy, 4), round(1 - h, 4)), w=w, h=h)
    return FaceCheck(True, "face_check",
                     f"One large stable face in {len(hits)} of {n} sampled frames; talking-head crop at "
                     f"x={crop.x:.3f}.", crop=crop, hits=len(hits), **base)


def unavailable(code: str, reason: str, frame_times_ms: list[int] | None = None,
                detector: dict[str, Any] | None = None) -> FaceCheck:
    return FaceCheck(False, code, reason, frame_times_ms=tuple(frame_times_ms or ()), detector=dict(detector or {}))


def run_face_check(detector: FaceDetector | None, video: Path, *, start_ms: int, end_ms: int, offset_ms: int,
                   format_start_s: float, src_w: int, src_h: int, work_dir: Path,
                   cancel: threading.Event | None = None, no_detector_reason: str = "No face detector.") -> FaceCheck:
    """Sample, detect, decide. Errors become a safe-fit result; ``proc.Cancelled`` propagates."""
    times = sample_times(start_ms, end_ms)
    if detector is None:
        return unavailable("no_detector", no_detector_reason, times)
    try:
        ident = dict(detector.identity())
    except Exception as e:  # noqa: BLE001 - a broken detector means safe fit
        return unavailable("face_check_failed", f"Face detector failed: {type(e).__name__}: {e}", times)
    try:
        frames = grab_frames(video, times, offset_ms=offset_ms, format_start_s=format_start_s, work_dir=work_dir,
                             cancel=cancel)
    except proc.Timeout as e:
        return unavailable("face_check_failed", f"Frame sampling timed out: {e}", times, ident)
    except (FaceCheckError, OSError) as e:
        return unavailable("face_check_failed", f"Frame sampling failed: {e}", times, ident)
    faces = []
    for t, png in zip(times, frames):
        try:
            found = detector.detect(png)
        except Exception as e:  # noqa: BLE001
            return unavailable("face_check_failed",
                               f"Face detector failed on the frame at {_fmt_s(t)}: {type(e).__name__}: {e}",
                               times, ident)
        faces.append(list(found))
    return evaluate(times, faces, src_w, src_h, ident)


# --- the real detector ----------------------------------------------------

class VisionDetector:
    """Apple Vision face rectangles (macOS, via pyobjc). Runs on-device."""

    def __init__(self) -> None:
        try:
            import Foundation  # type: ignore[import-not-found]
            import Vision  # type: ignore[import-not-found]
        except ImportError as e:
            raise DetectorUnavailable(f"Apple Vision is not available ({e}); it needs macOS and pyobjc.") from None
        try:
            req = Vision.VNDetectFaceRectanglesRequest.alloc().init()
            self._revision = int(req.revision())
        except Exception as e:  # noqa: BLE001 - e.g. a pyobjc/macOS mismatch
            raise DetectorUnavailable(f"Apple Vision could not start: {type(e).__name__}: {e}") from None
        self._foundation, self._vision = Foundation, Vision

    def identity(self) -> dict[str, Any]:
        return {"backend": "apple-vision", "request": "VNDetectFaceRectanglesRequest", "revision": self._revision}

    def detect(self, png: bytes) -> list[Face]:
        data = self._foundation.NSData.dataWithBytes_length_(png, len(png))
        handler = self._vision.VNImageRequestHandler.alloc().initWithData_options_(data, {})
        req = self._vision.VNDetectFaceRectanglesRequest.alloc().init()
        req.setRevision_(self._revision)
        ok, err = handler.performRequests_error_([req], None)
        if not ok:
            raise FaceCheckError(f"Vision request failed: {err}")
        out = []
        for obs in req.results() or []:
            b = obs.boundingBox()
            f = vision_box_to_face(b.origin.x, b.origin.y, b.size.width, b.size.height, float(obs.confidence()))
            if f is not None:
                out.append(f)
        out.sort(key=lambda f: (f.x, f.y, f.w, f.h))
        return out


def vision_box_to_face(x: float, y_bottom: float, w: float, h: float, confidence: float) -> Face | None:
    """Vision's normalized box (origin bottom-left) as a top-left ``Face``, clipped to the frame."""
    y = 1.0 - y_bottom - h
    x0, y0 = max(0.0, x), max(0.0, y)
    x1, y1 = min(1.0, x + w), min(1.0, y + h)
    if x1 <= x0 or y1 <= y0:
        return None
    return Face(x0, y0, x1 - x0, y1 - y0, confidence)


def default_detector() -> FaceDetector:
    """The configured detector. Raises DetectorUnavailable with a reason when there is none."""
    if os.environ.get(ENV_SWITCH, "1").strip() == "0":
        raise DetectorUnavailable(f"The face check is turned off ({ENV_SWITCH}=0).")
    return VisionDetector()
