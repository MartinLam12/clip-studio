"""Single JPEG frames from a VOD's fetched video, for layout setup.

docs/SPEC.md "API and routes": ``GET /vods/{id}/frames?t=ms,ms,ms``. Times are
on the canonical VOD timeline. A video asset (full source or section) covers
``offset_ms + [first video frame, video end)``; seeking follows the renderer:
file time = (t - offset_ms) / 1000, and ffmpeg's ``-ss`` counts from the
container start. argv only; the output is read from a pipe, nothing is written.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

from app.media import MediaInfo, ProbeError, probe

FRAME_TIMEOUT_S = 30
MAX_FRAMES = 3
JPEG_QUALITY = "3"  # mjpeg -q:v, 2 (best) .. 31


class FrameError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class VideoSource:
    asset_id: str
    path: Path
    offset_ms: int
    info: MediaInfo

    @property
    def start_ms(self) -> int:
        """First VOD time with a video frame."""
        return self.offset_ms + int(round(self.info.video_start_s * 1000))

    @property
    def end_ms(self) -> int:
        """End of the last video frame (exclusive)."""
        return self.offset_ms + int(self.info.video_end_s * 1000)

    def covers(self, t_ms: int) -> bool:
        return self.start_ms <= t_ms < self.end_ms


def open_source(asset_id: str, path: Path, offset_ms: int | None) -> VideoSource:
    try:
        info = probe(path, timeout_s=FRAME_TIMEOUT_S)
    except ProbeError as e:
        raise FrameError("probe_failed", f"could not read video asset {asset_id}: {e}") from None
    if info.rotation or info.sar != 1:
        raise FrameError("unsupported_source", f"video asset {asset_id} is rotated or has non-square pixels")
    return VideoSource(asset_id=asset_id, path=path, offset_ms=offset_ms or 0, info=info)


def default_times(sources: list[VideoSource], n: int = MAX_FRAMES) -> list[int]:
    """``n`` times spread over the covered video: at 1/2n, 3/2n, ... of the total length.

    With one section per VOD point this lands in different sections, so the
    frames come from different points in the VOD.
    """
    spans = sorted((s.start_ms, s.end_ms) for s in sources if s.end_ms > s.start_ms)
    total = sum(b - a for a, b in spans)
    if total <= 0:
        return []
    times = []
    for k in range(n):
        target = total * (2 * k + 1) // (2 * n)
        for a, b in spans:
            if target < b - a:
                times.append(a + target)
                break
            target -= b - a
    return times


def pick_source(sources: list[VideoSource], t_ms: int) -> VideoSource | None:
    """The covering source whose start is furthest before ``t_ms`` (most decoded context)."""
    covering = [s for s in sources if s.covers(t_ms)]
    return max(covering, key=lambda s: (t_ms - s.start_ms, s.asset_id), default=None)


def extract_jpeg(source: VideoSource, t_ms: int) -> bytes:
    file_t = (t_ms - source.offset_ms) / 1000
    ss = max(0.0, file_t - source.info.format_start_s)
    argv = [
        "ffmpeg", "-nostdin", "-hide_banner", "-v", "error",
        "-ss", f"{ss:.3f}", "-i", f"file:{source.path.resolve()}",
        "-map", "0:v:0", "-frames:v", "1", "-an", "-sn", "-dn",
        "-c:v", "mjpeg", "-q:v", JPEG_QUALITY, "-f", "image2pipe", "pipe:1",
    ]
    try:
        res = subprocess.run(argv, capture_output=True, timeout=FRAME_TIMEOUT_S, check=False)
    except subprocess.TimeoutExpired:
        raise FrameError("frame_timeout", f"frame at {t_ms} ms took over {FRAME_TIMEOUT_S} s") from None
    if res.returncode != 0 or not res.stdout.startswith(b"\xff\xd8"):
        tail = res.stderr.decode("utf-8", "replace").strip()[-300:]
        raise FrameError("frame_failed", f"could not extract a frame at {t_ms} ms: {tail or 'no output'}")
    return res.stdout
