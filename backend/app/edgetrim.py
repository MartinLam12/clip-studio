"""Edge silence trim (docs/SPEC.md "Layout and visual style > Audio", test T38).

"Trim at most 1 s of silence per edge when no speech or action is cut."

The packager calls :func:`trim_clip` with the clip's interval before it builds
ClipSpec revision 1, so the spec's segment is already the trimmed interval
(captions, hook and face check all follow it).

Rule
----
* The clip's audio is decoded around each edge (16 kHz mono) and cut into
  20 ms frames. A frame is *silent* when its RMS level is at or below
  ``SILENCE_DBFS`` (-50 dBFS by default). A frame that could not be decoded
  (the audio stops early) counts as sound, never as silence.
* Head: the trim is the run of silent frames from the clip start, minus a
  200 ms guard kept before the first sound, capped at 1 s. Tail: the same,
  mirrored, from the clip end.
* Speech: no transcript word may lie in the trimmed part, and the trim stops
  200 ms before the nearest word. Only a part that ASR transcribed is
  trimmed: where ASR failed (or never ran) speech is unknown, and quiet
  speech under the threshold could be cut, so that edge is kept whole.
* "Action" is read as sound (task W4-T1: never cut a loud moment). A loud
  frame is not silent, so it is never cut. Visual action is not checked.
* Trims under 100 ms are dropped. The clip is never trimmed below 10 s
  (``MIN_LEN_MS``); a shorter clip is left as it is.
* No audio stream, a decode error, a probe error or a timeout means no trim,
  never a failed clip. Cancellation still stops the job.
* ``CLIPSTUDIO_EDGE_TRIM=0`` turns the trim off; ``CLIPSTUDIO_TRIM_SILENCE_DB``
  sets the threshold (a number between -90 and -20).
"""

from __future__ import annotations

import math
import os
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Any, Protocol

import numpy as np

from app import media, proc

MAX_TRIM_MS = 1_000
FRAME_MS = 20
GUARD_MS = 200
MIN_TRIM_MS = 100
MIN_LEN_MS = 10_000
SILENCE_DBFS = -50.0
SAMPLE_RATE = 16_000
SPAN_MS = MAX_TRIM_MS + GUARD_MS  # audio read at each edge
DECODE_TIMEOUT_S = 60
ENV_SWITCH = "CLIPSTUDIO_EDGE_TRIM"
ENV_THRESHOLD = "CLIPSTUDIO_TRIM_SILENCE_DB"


class TimedWord(Protocol):
    start_ms: int
    end_ms: int


@dataclass(frozen=True, slots=True)
class EdgeTrim:
    start_ms: int
    end_ms: int
    head_ms: int
    tail_ms: int
    code: str  # trimmed / none / off / no_audio / no_transcript / trim_failed
    reason: str

    def as_json(self) -> dict[str, Any]:
        return {"start_ms": self.start_ms, "end_ms": self.end_ms, "head_ms": self.head_ms,
                "tail_ms": self.tail_ms, "code": self.code, "reason": self.reason}


def threshold_dbfs(environ: Mapping[str, str] | None = None) -> float:
    env = os.environ if environ is None else environ
    raw = env.get(ENV_THRESHOLD, "").strip()
    if not raw:
        return SILENCE_DBFS
    try:
        value = float(raw)
    except ValueError:
        return SILENCE_DBFS
    return value if math.isfinite(value) and -90 <= value <= -20 else SILENCE_DBFS


def enabled(environ: Mapping[str, str] | None = None) -> bool:
    env = os.environ if environ is None else environ
    return env.get(ENV_SWITCH, "1").strip().lower() not in {"0", "false", "off", "no"}


def frame_levels(samples: np.ndarray, frames: int) -> list[float]:
    """RMS level in dBFS of each 20 ms frame of 16-bit samples; missing frames are +inf (sound)."""
    n = SAMPLE_RATE * FRAME_MS // 1000
    out: list[float] = []
    for i in range(frames):
        chunk = samples[i * n:(i + 1) * n]
        if len(chunk) < n:
            out.append(math.inf)
            continue
        rms = math.sqrt(float(np.mean(np.square(chunk.astype(np.float64)))))
        out.append(-math.inf if rms == 0 else 20 * math.log10(rms / 32768))
    return out


def _silent_run(levels: Iterable[float], threshold: float) -> int:
    run = 0
    for level in levels:
        if not level <= threshold:  # NaN and inf are sound
            break
        run += 1
    return run


def _covered_after(t: int, transcribed: Iterable[tuple[int, int]]) -> int:
    """End of the transcribed window holding VOD time ``t`` (``t`` itself if none does)."""
    return max((b for a, b in transcribed if a <= t < b), default=t)


def _covered_before(t: int, transcribed: Iterable[tuple[int, int]]) -> int:
    """Start of the transcribed window holding the moment just before ``t`` (``t`` if none does)."""
    return min((a for a, b in transcribed if a < t <= b), default=t)


def plan_trim(start_ms: int, end_ms: int, head_levels: Sequence[float], tail_levels: Sequence[float],
              words: Iterable[TimedWord], *, transcribed: Sequence[tuple[int, int]],
              threshold: float = SILENCE_DBFS) -> EdgeTrim:
    """Trim for ``[start_ms, end_ms)``.

    ``head_levels`` are 20 ms frames from ``start_ms`` forward; ``tail_levels``
    are 20 ms frames in time order, the last one ending at ``end_ms``.
    ``transcribed`` are the ``[start, end)`` windows that ASR transcribed
    successfully: a part with no transcript is never trimmed (quiet speech
    under the threshold would otherwise go unseen).
    """
    length = end_ms - start_ms
    if length < MIN_LEN_MS:
        return EdgeTrim(start_ms, end_ms, 0, 0, "none", f"The clip is under {MIN_LEN_MS // 1000} s, so it is not trimmed.")
    head = _silent_run(head_levels, threshold) * FRAME_MS - GUARD_MS
    tail = _silent_run(reversed(tail_levels), threshold) * FRAME_MS - GUARD_MS
    head = min(MAX_TRIM_MS, head, _covered_after(start_ms, transcribed) - start_ms)
    tail = min(MAX_TRIM_MS, tail, end_ms - _covered_before(end_ms, transcribed))
    for w in words:
        if w.end_ms > start_ms and w.start_ms < end_ms:  # in the clip, or crossing an edge
            head = min(head, w.start_ms - start_ms - GUARD_MS)
            tail = min(tail, end_ms - w.end_ms - GUARD_MS)
    head = head if head >= MIN_TRIM_MS else 0
    tail = tail if tail >= MIN_TRIM_MS else 0
    budget = length - MIN_LEN_MS
    head = min(head, budget)
    tail = min(tail, budget - head)
    head = head if head >= MIN_TRIM_MS else 0
    tail = tail if tail >= MIN_TRIM_MS else 0
    if head == 0 and tail == 0:
        return EdgeTrim(start_ms, end_ms, 0, 0, "none", "No silence at either edge to trim.")
    return EdgeTrim(start_ms + head, end_ms - tail, head, tail, "trimmed",
                    f"Trimmed {head} ms of silence at the start and {tail} ms at the end.")


def decode_levels(path: Path, *, t0_ms: int, span_ms: int, offset_ms: int, format_start_s: float, work: Path,
                  cancel: Event | None = None) -> list[float]:
    """Levels of the 20 ms frames of VOD time ``[t0_ms, t0_ms + span_ms)`` in a file whose pts 0 is ``offset_ms``.

    Raises ``RuntimeError`` if ffmpeg fails. Frames before the file's start or
    past its audio count as sound.
    """
    frames = span_ms // FRAME_MS
    lead = max(0, offset_ms + round(format_start_s * 1000) - t0_ms)  # VOD time before the file starts
    ss = max(0.0, (t0_ms - offset_ms) / 1000 - format_start_s)
    out = work / f"edge_{t0_ms}.raw"
    argv = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-ss", f"{ss:.6f}", "-t", f"{span_ms / 1000:.6f}", "-i", f"file:{Path(path).resolve()}",
            "-map", "0:a:0", "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", "-f", "s16le",
            f"file:{out.resolve()}"]
    res = proc.run(argv, timeout_s=DECODE_TIMEOUT_S, cancel=cancel)
    if res.returncode != 0:
        raise RuntimeError(f"ffmpeg could not decode the clip's audio: {res.stderr.strip()[-300:]}")
    samples = np.frombuffer(out.read_bytes(), dtype="<i2")
    out.unlink(missing_ok=True)
    levels = frame_levels(samples, frames)
    lead_frames = -(-lead // FRAME_MS)
    if lead_frames:  # audio starts late: the first frames are unknown
        levels = [math.inf] * min(frames, lead_frames) + levels[:max(0, frames - lead_frames)]
    return levels


def trim_clip(path: Path, *, start_ms: int, end_ms: int, offset_ms: int, words: Iterable[TimedWord],
              transcribed: Sequence[tuple[int, int]], work: Path, cancel: Event | None = None,
              environ: Mapping[str, str] | None = None) -> EdgeTrim:
    """Measure the clip's edges in ``path`` and plan the trim. Never raises except on cancellation."""
    if not enabled(environ):
        return EdgeTrim(start_ms, end_ms, 0, 0, "off", f"Edge trim is turned off ({ENV_SWITCH}=0).")
    if end_ms - start_ms < MIN_LEN_MS:
        return plan_trim(start_ms, end_ms, [], [], (), transcribed=transcribed)
    if _covered_after(start_ms, transcribed) == start_ms and _covered_before(end_ms, transcribed) == end_ms:
        return EdgeTrim(start_ms, end_ms, 0, 0, "no_transcript",
                        "Neither edge has a transcript, so speech there is unknown and nothing is trimmed.")
    try:
        info = media.probe(path)
        if not info.has_audio:
            return EdgeTrim(start_ms, end_ms, 0, 0, "no_audio", "The source has no audio, so it is not trimmed.")
        work.mkdir(parents=True, exist_ok=True)
        kw = dict(span_ms=SPAN_MS, offset_ms=offset_ms, format_start_s=info.format_start_s, work=work, cancel=cancel)
        head = decode_levels(path, t0_ms=start_ms, **kw)
        tail = decode_levels(path, t0_ms=end_ms - SPAN_MS, **kw)
        if cancel is not None and cancel.is_set():
            raise proc.Cancelled("cancelled during edge trim")
    except proc.Cancelled:
        raise
    except Exception as e:  # noqa: BLE001 - an optional check: anything but cancellation means no trim
        return EdgeTrim(start_ms, end_ms, 0, 0, "trim_failed",
                        f"Could not measure the edges' audio: {type(e).__name__}: {e}")
    return plan_trim(start_ms, end_ms, head, tail, words, transcribed=transcribed,
                     threshold=threshold_dbfs(environ))
