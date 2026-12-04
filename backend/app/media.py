"""Media probing (ffprobe via argv, never a shell).

Ingest, audio extraction and section download land here in Week 2.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

PROBE_TIMEOUT_S = 120


class ProbeError(RuntimeError):
    """ffprobe failed or the file has no usable video stream."""


class ProbeTimeout(ProbeError):
    """ffprobe did not finish in time (worth retrying; the file may be fine)."""


@dataclass(frozen=True, slots=True)
class MediaInfo:
    width: int  # coded size of the first video stream
    height: int
    sar: Fraction  # sample aspect ratio; 1 means square pixels
    rotation: int  # degrees from the display matrix, 0 if none
    frame_rate: Fraction | None
    format_start_s: float  # container start (min over streams); ffmpeg -ss is relative to this
    video_start_s: float
    video_end_s: float  # last video timestamp + frame; container end if the stream has no duration
    duration_s: float
    video_codec: str
    audio_codec: str | None  # None means no audio stream
    video_frames: int | None  # decoded frame count, only with count_frames=True

    @property
    def has_audio(self) -> bool:
        return self.audio_codec is not None


def _fraction(text: str | None) -> Fraction | None:
    if not text or text in ("0:1", "0/0", "N/A"):
        return None
    try:
        return Fraction(text.replace(":", "/"))
    except (ValueError, ZeroDivisionError):
        return None


def _float(text: str | None, default: float = 0.0) -> float:
    try:
        return float(text) if text not in (None, "N/A") else default
    except ValueError:
        return default


def _rotation(stream: dict) -> int:
    for side in stream.get("side_data_list", []) or []:
        if "rotation" in side:
            return int(round(float(side["rotation"]))) % 360
    tag = (stream.get("tags") or {}).get("rotate")
    return int(tag) % 360 if tag else 0


def probe(path: Path, *, count_frames: bool = False, timeout_s: float = PROBE_TIMEOUT_S) -> MediaInfo:
    argv = ["ffprobe", "-v", "error"]
    if count_frames:
        argv += ["-count_frames"]
    argv += ["-show_streams", "-show_format", "-of", "json", f"file:{Path(path).resolve()}"]
    try:
        res = subprocess.run(argv, capture_output=True, text=True, timeout=timeout_s, check=False)
    except subprocess.TimeoutExpired as e:
        raise ProbeTimeout(f"ffprobe timed out after {timeout_s} s on {path}") from e
    if res.returncode != 0:
        raise ProbeError(f"ffprobe failed on {path}: {res.stderr.strip()[-500:]}")
    data = json.loads(res.stdout or "{}")
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if video is None:
        raise ProbeError(f"{path} has no video stream")
    fmt = data.get("format", {})
    frames = video.get("nb_read_frames") if count_frames else None
    format_start = _float(fmt.get("start_time"))
    video_start = _float(video.get("start_time"), format_start)
    video_duration = _float(video.get("duration"), -1.0)
    video_end = video_start + video_duration if video_duration > 0 else format_start + _float(fmt.get("duration"))
    return MediaInfo(
        width=int(video["width"]),
        height=int(video["height"]),
        sar=_fraction(video.get("sample_aspect_ratio")) or Fraction(1),
        rotation=_rotation(video),
        frame_rate=_fraction(video.get("r_frame_rate")),
        format_start_s=format_start,
        video_start_s=video_start,
        video_end_s=video_end,
        duration_s=_float(fmt.get("duration")),
        video_codec=str(video.get("codec_name", "")),
        audio_codec=str(audio["codec_name"]) if audio is not None else None,
        video_frames=int(frames) if frames not in (None, "N/A") else None,
    )
