"""Moment-scoring signals: audio loudness and chat activity in 5 s bins.

docs/SPEC.md "Moment scoring" (rows Bin, Normalize, Align chat) and
"Component contracts > Signals": audio and chat in, bin arrays plus an
availability mask out. Missing data is masked, never zero.

Pipeline, all on the canonical VOD timeline in integer milliseconds:

1. **Bin.** ``ceil(duration / 5 s)`` bins from time 0; the last one may be
   short and is duration-weighted (chat counts are divided by its weight).
2. **Raw signal.** Audio: mean-square level of each bin in dBFS (16 kHz mono
   PCM, floor -70 dB), minus the mean of the trailing baseline. Chat: messages
   per (full) bin minus the mean of the trailing 10 minutes. The baseline uses
   only earlier *valid* bins; a bin with no valid history is masked.
3. **Normalize.** Per-VOD z-score over valid bins, clipped to [-5, 5]. A series
   with fewer than two valid bins or sigma < 1e-8 is *inactive*: every bin is
   masked, so fusion (W3-S2) treats it as unavailable everywhere.
4. **Align chat.** Shift chat back by the chat lag (default 15 s = 3 bins,
   0-30 s in 5 s steps). Bins shifted in past the end are masked.

Values under a mask are placeholders (0.0) and must not be read; in JSON they
are ``null``. Everything here is pure and deterministic except
:func:`decode_pcm16k`, which runs ffmpeg with an argv list.
"""

from __future__ import annotations

import math
import os
import wave
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import numpy as np

SIGNALS_SCHEMA_VERSION = 1
BIN_MS = 5000
CHAT_BASELINE_MS = 600_000  # spec: trailing 10-minute baseline
AUDIO_BASELINE_MS = 120_000  # spec says only "trailing baseline"; see docs/PROGRESS.md
DEFAULT_CHAT_LAG_MS = 15_000
MAX_CHAT_LAG_MS = 30_000
Z_CLIP = 5.0
MIN_SIGMA = 1e-8
PCM_RATE = 16_000
SILENCE_FLOOR_DB = -70.0
MIN_AUDIO_COVERAGE = 0.9  # a bin needs 90% of its span covered by decoded audio
MIN_CHAT_LAST_BIN_WEIGHT = 0.5  # a shorter last bin is too short for a chat rate


class SignalsError(Exception):
    """Audio could not be decoded or read."""


# ------------------------------------------------------------------- bins

def _check_duration(duration_ms: object) -> int:
    if isinstance(duration_ms, bool) or not isinstance(duration_ms, int) or duration_ms <= 0:
        raise ValueError(f"duration_ms must be a positive int, got {duration_ms!r}")
    return duration_ms


def bin_count(duration_ms: int) -> int:
    return -(-_check_duration(duration_ms) // BIN_MS)


def bin_weights(duration_ms: int) -> np.ndarray:
    """1.0 for every full bin; the last bin's covered fraction of 5 s."""
    n = bin_count(duration_ms)
    w = np.ones(n)
    w[-1] = (duration_ms - (n - 1) * BIN_MS) / BIN_MS
    return w


@dataclass(frozen=True, eq=False)
class Series:
    """One signal over all bins. ``mask[i]`` is True where ``values[i]`` is valid."""

    name: str
    values: np.ndarray
    mask: np.ndarray
    active: bool = True
    available: bool = True  # False: the source itself is missing (e.g. no chat)
    reason: str | None = None

    def __post_init__(self) -> None:
        if self.values.shape != self.mask.shape or self.values.ndim != 1:
            raise ValueError("values and mask must be 1-D and the same length")


def against_trailing_baseline(values: np.ndarray, mask: np.ndarray, window_bins: int) -> tuple[np.ndarray, np.ndarray]:
    """``values[i] - mean(valid values in [i - window, i))``; masked where there is no valid history."""
    if window_bins < 1:
        raise ValueError("window_bins must be >= 1")
    v = np.where(mask, values, 0.0).astype(float)
    m = mask.astype(float)
    csum = np.concatenate([[0.0], np.cumsum(v)])
    ccount = np.concatenate([[0.0], np.cumsum(m)])
    idx = np.arange(len(values))
    lo = np.maximum(idx - window_bins, 0)
    hist_sum = csum[idx] - csum[lo]
    hist_count = ccount[idx] - ccount[lo]
    ok = mask & (hist_count > 0)
    baseline = np.divide(hist_sum, hist_count, out=np.zeros_like(hist_sum), where=hist_count > 0)
    return np.where(ok, values - baseline, 0.0), ok


def chat_rate(times_ms: list[int] | np.ndarray, duration_ms: int) -> tuple[np.ndarray, np.ndarray]:
    """Messages per full bin. Times outside [0, duration] are dropped; t == duration goes to the last bin.

    A last bin shorter than half a bin is masked: scaling a count from, say,
    1 ms up to 5 s turns one message into thousands and would inflate sigma
    for the whole VOD.
    """
    n = bin_count(duration_ms)
    weights = bin_weights(duration_ms)
    t = np.asarray(times_ms, dtype=np.int64)
    t = t[(t >= 0) & (t <= duration_ms)]
    idx = np.minimum(t // BIN_MS, n - 1)
    counts = np.bincount(idx, minlength=n).astype(float)
    mask = weights >= MIN_CHAT_LAST_BIN_WEIGHT
    return np.where(mask, counts / weights, 0.0), mask


def chat_signal(times_ms: list[int] | np.ndarray, duration_ms: int) -> Series:
    rate, mask = chat_rate(times_ms, duration_ms)
    values, mask = against_trailing_baseline(rate, mask, CHAT_BASELINE_MS // BIN_MS)
    return Series("chat", values, mask)


def audio_signal(level_db: np.ndarray, duration_ms: int) -> Series:
    """``level_db`` has one entry per bin; NaN marks bins without audio."""
    level_db = np.asarray(level_db, dtype=float)
    if level_db.shape != (bin_count(duration_ms),):
        raise ValueError(f"audio has {level_db.size} bins, expected {bin_count(duration_ms)}")
    mask = np.isfinite(level_db)
    values, mask = against_trailing_baseline(np.where(mask, level_db, 0.0), mask, AUDIO_BASELINE_MS // BIN_MS)
    return Series("audio", values, mask)


# -------------------------------------------------------------- normalize

def normalize(s: Series) -> Series:
    """Z-score over valid bins, clipped to [-5, 5]; constant or near-constant -> inactive."""
    n = int(s.mask.sum())
    if n >= 2:
        valid = s.values[s.mask].astype(float)
        mean = float(valid.mean())
        sigma = float(valid.std())
        if math.isfinite(sigma) and sigma >= MIN_SIGMA:
            z = np.clip((s.values - mean) / sigma, -Z_CLIP, Z_CLIP)
            return replace(s, values=np.where(s.mask, z, 0.0), active=True)
        reason = "constant"
    else:
        reason = "too few valid bins"
    return replace(s, values=np.zeros_like(s.values, dtype=float), mask=np.zeros_like(s.mask),
                   active=False, reason=s.reason or reason)


# ---------------------------------------------------------------- chat lag

def lag_bins(lag_ms: int) -> int:
    if (isinstance(lag_ms, bool) or not isinstance(lag_ms, int) or not 0 <= lag_ms <= MAX_CHAT_LAG_MS
            or lag_ms % BIN_MS):
        raise ValueError(f"chat lag must be 0-{MAX_CHAT_LAG_MS} ms in {BIN_MS} ms steps, got {lag_ms!r}")
    return lag_ms // BIN_MS


def shift_back(s: Series, lag_ms: int) -> Series:
    """Chat reacts after the moment: value at bin i comes from bin i + k. The last k bins are masked."""
    k = lag_bins(lag_ms)
    if k == 0:
        return s
    n = len(s.values)
    values = np.zeros(n, dtype=float)
    mask = np.zeros(n, dtype=bool)
    if k < n:
        values[: n - k] = s.values[k:]
        mask[: n - k] = s.mask[k:]
    active = s.active and bool(mask.any())
    reason = s.reason if active or not s.active else "no bins left after chat lag"
    return replace(s, values=values, mask=mask, active=active, reason=reason)


# ----------------------------------------------------------------- signals

def _missing(name: str, n: int, reason: str) -> Series:
    return Series(name, np.zeros(n), np.zeros(n, bool), active=False, available=False, reason=reason)


def _rounded(values: np.ndarray, mask: np.ndarray) -> list[float | None]:
    return [round(float(v), 6) if m else None for v, m in zip(values, mask)]


@dataclass(frozen=True, eq=False)
class Signals:
    duration_ms: int
    chat_lag_ms: int
    audio: Series
    chat: Series
    n_bins: int = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "n_bins", bin_count(self.duration_ms))

    def to_json(self) -> dict[str, Any]:
        def one(s: Series) -> dict[str, Any]:
            return {"available": s.available, "active": s.active, "reason": s.reason, "z": _rounded(s.values, s.mask)}

        return {"schema_version": SIGNALS_SCHEMA_VERSION, "bin_ms": BIN_MS, "duration_ms": self.duration_ms,
                "n_bins": self.n_bins, "chat_lag_ms": self.chat_lag_ms,
                "audio": one(self.audio), "chat": one(self.chat)}

    @classmethod
    def from_json(cls, doc: dict[str, Any]) -> Signals:
        if doc.get("schema_version") != SIGNALS_SCHEMA_VERSION or doc.get("bin_ms") != BIN_MS:
            raise ValueError("unsupported signals document")

        def one(name: str) -> Series:
            d = doc[name]
            z = d["z"]
            mask = np.array([v is not None for v in z], dtype=bool)
            values = np.array([0.0 if v is None else float(v) for v in z])
            return Series(name, values, mask, active=bool(d["active"]), available=bool(d["available"]),
                          reason=d["reason"])

        lag_bins(doc["chat_lag_ms"])
        out = cls(int(doc["duration_ms"]), doc["chat_lag_ms"], one("audio"), one("chat"))
        if out.n_bins != doc["n_bins"] or len(out.audio.values) != out.n_bins or len(out.chat.values) != out.n_bins:
            raise ValueError("signals document has the wrong number of bins")
        return out


def compute_signals(duration_ms: int, *, audio_db: np.ndarray | None, chat_times_ms: list[int] | None,
                    chat_lag_ms: int = DEFAULT_CHAT_LAG_MS) -> Signals:
    """Normalized, chat-aligned signals. ``None`` means that source is unavailable."""
    n = bin_count(duration_ms)
    lag_bins(chat_lag_ms)  # validate before any work
    audio = (normalize(audio_signal(audio_db, duration_ms)) if audio_db is not None
             else _missing("audio", n, "audio unavailable"))
    chat = (shift_back(normalize(chat_signal(chat_times_ms, duration_ms)), chat_lag_ms)
            if chat_times_ms is not None else _missing("chat", n, "chat unavailable"))
    return Signals(duration_ms, chat_lag_ms, audio, chat)


# ------------------------------------------------------------------ audio

def decode_pcm16k(run: Any, src: Path, dst: Path, *, timeout_s: float, cancel: Any = None) -> None:
    """First audio stream -> 16 kHz mono s16 WAV (also the ASR input format).

    Decodes to a ``.part`` sibling and renames into place only on success, so
    ``dst`` is never a partial file. The audio is assumed to start at VOD time
    0 (the full Audio_Only rendition, asset ``offset_ms`` 0); section files
    with an offset are not a valid input here.
    """
    part = dst.with_name(dst.name + ".part")
    argv = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", f"file:{src}", "-map", "0:a:0", "-vn",
            "-ac", "1", "-ar", str(PCM_RATE), "-c:a", "pcm_s16le", "-f", "wav", f"file:{part}"]
    try:
        res = run(argv, timeout_s=timeout_s, cancel=cancel) if cancel is not None else run(argv, timeout_s=timeout_s)
        if res.returncode != 0:
            raise SignalsError(f"ffmpeg could not decode audio: {res.stderr.strip()[-500:]}")
        os.replace(part, dst)
    finally:
        part.unlink(missing_ok=True)


def loudness_bins(wav_path: Path, duration_ms: int) -> np.ndarray:
    """Mean-square level per bin in dBFS from a 16 kHz mono s16 WAV.

    Bins less than 90% covered by the file are NaN (masked later). Digital
    silence is clamped to -70 dB. Reads one bin at a time, so a 4 h file needs
    no more memory than a 5 s chunk.
    """
    n = bin_count(duration_ms)
    weights = bin_weights(duration_ms)
    out = np.full(n, np.nan)
    try:
        w = wave.open(str(wav_path), "rb")
    except (wave.Error, EOFError, OSError) as e:
        raise SignalsError(f"cannot read {wav_path.name}: {e}") from None
    with w:
        if w.getnchannels() != 1 or w.getsampwidth() != 2 or w.getframerate() != PCM_RATE:
            raise SignalsError(f"{wav_path.name} is not 16 kHz mono 16-bit WAV")
        per_bin = PCM_RATE * BIN_MS // 1000
        floor_ms = 10 ** (SILENCE_FLOOR_DB / 10)
        for i in range(n):
            want = int(round(per_bin * weights[i]))
            raw = w.readframes(want)
            got = len(raw) // 2
            if got == 0 or got < MIN_AUDIO_COVERAGE * want:
                break  # file ended: this bin and all later ones stay NaN
            x = np.frombuffer(raw[: got * 2], dtype="<i2").astype(np.float64) / 32768.0
            ms = float(np.mean(x * x))
            out[i] = 10 * math.log10(ms) if ms > floor_ms else SILENCE_FLOOR_DB
    return out
