"""ASR behind one interface (docs/SPEC.md "Component contracts > Transcribe").

No backend is chosen yet (W2-A2, after the W2-A1 benchmark). This module holds
the contract every backend adapter follows, plus a fake adapter for tests.

Contract
--------
* Input: a 16 kHz mono PCM WAV of one audio window, and its duration.
* Output: an :class:`AsrResult` with word times in milliseconds *relative to the
  start of that file*. Mapping to VOD time is the caller's job (W2-A2, T16).
* ``words == ()`` means the backend ran and found no speech (confirmed silence).
  Any failure raises :class:`AsrError` instead. The two must never be confused:
  both render without captions, with different warnings (``no_speech`` vs
  ``asr_failed``, see :mod:`app.caption_words`, T19).
* Cancel raises :class:`app.proc.Cancelled`.

Real adapters turn their raw output into words with :func:`normalize_words`, so
every backend's words are trimmed, finite, inside the file, ordered and
non-overlapping.

Some backends split one written word into tokens ("502" + ",000", "y" +
"'all"). The adapter knows its own convention (whisper marks a new word with a
leading space) and sets ``joins_previous`` on a token that continues the word
before it; captions join such tokens back into one word.
"""

from __future__ import annotations

import math
import os
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.proc import Cancelled


class AsrError(Exception):
    """The backend failed. Distinct from an empty result, which means no speech."""


class AsrWord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str = Field(min_length=1)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    prob: float | None = Field(default=None, ge=0.0, le=1.0, allow_inf_nan=False)
    # This token continues the previous word (no space between them).
    joins_previous: bool = False

    @field_validator("text", mode="before")
    @classmethod
    def _strip(cls, v: object) -> object:
        return v.strip() if isinstance(v, str) else v

    @model_validator(mode="after")
    def _ordered(self) -> AsrWord:
        if self.end_ms < self.start_ms:
            raise ValueError("end_ms is before start_ms")
        return self


class AsrResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    words: tuple[AsrWord, ...]
    backend: str = Field(min_length=1)
    model: str = Field(min_length=1)
    backend_version: str | None = None
    language: str | None = None

    @model_validator(mode="after")
    def _sorted(self) -> AsrResult:
        for prev, cur in zip(self.words, self.words[1:]):
            if cur.start_ms < prev.end_ms:
                raise ValueError("words must be ordered and must not overlap")
        return self

    def cache_identity(self) -> dict[str, str | None]:
        """The parts of an ASR cache key that come from the backend (SPEC "Cache keys")."""
        return {
            "backend": self.backend,
            "model": self.model,
            "backend_version": self.backend_version,
            "language": self.language,
        }


@dataclass(frozen=True, slots=True)
class RawWord:
    """A word as a backend reports it: seconds from the file start, maybe junk."""

    text: str
    start_s: float
    end_s: float
    prob: float | None = None
    joins_previous: bool = False


def _finite(x: object) -> bool:
    return isinstance(x, (int, float)) and math.isfinite(x)


def normalize_words(raw: Iterable[RawWord], *, duration_ms: int) -> list[AsrWord]:
    """Clean a backend's raw words into a valid, ordered, in-file word list.

    Drops words with empty text, non-finite times, or that lie wholly outside
    ``[0, duration_ms)``. Clamps the rest into the file, turns an inverted word
    into a zero-length one, and pushes a word that starts before the previous
    one ends to that end. A probability outside [0, 1] becomes None.
    Raw words are taken in the order given (backends emit them in time order).
    ``joins_previous`` is kept only when the raw word just before was kept, so
    a token never joins onto a different word than the one it followed.
    """
    out: list[AsrWord] = []
    prev_end = 0
    prev_kept = False
    for r in raw:
        kept, prev_kept = prev_kept, False
        text = r.text.strip() if isinstance(r.text, str) else ""
        if not text or not _finite(r.start_s) or not _finite(r.end_s):
            continue
        # Bound the seconds first so a huge finite time cannot overflow round().
        lim = duration_ms / 1000 + 1.0
        start = round(min(max(r.start_s, -1.0), lim) * 1000)
        end = round(min(max(r.end_s, -1.0), lim) * 1000)
        if start >= duration_ms or end < 0:
            continue
        start = max(start, 0, prev_end)
        if start >= duration_ms:  # pushed to the file end by an earlier word
            continue
        end = min(max(end, start), duration_ms)
        start = min(start, end)
        prob = r.prob if _finite(r.prob) and 0.0 <= r.prob <= 1.0 else None  # type: ignore[operator]
        joins = bool(r.joins_previous) and kept
        out.append(AsrWord(text=text, start_ms=start, end_ms=end, prob=prob, joins_previous=joins))
        prev_end = end
        prev_kept = True
    return out


WINDOW_TAIL_MS = 500


def drop_window_tail(result: AsrResult, *, window_ms: int, at_vod_end: bool,
                     tail_ms: int = WINDOW_TAIL_MS) -> AsrResult:
    """Drop words that start in the last ``tail_ms`` of an ASR window, unless the window ends at the VOD end.

    A window cut mid-speech makes whisper invent words in its last moments
    (W2-A1 found 3-14 of them in the last 0.4 s). Windows are padded ±60 s
    around what is clipped, so the tail is never inside a clip, except at the
    VOD end, where the audio really ends and nothing is cut. ``result`` is
    relative to the window file, which is ``window_ms`` long. A word that
    starts before the tail and runs into it is kept.
    """
    if at_vod_end:
        return result
    cut = window_ms - tail_ms
    return result.model_copy(update={"words": tuple(w for w in result.words if w.start_ms < cut)})


@runtime_checkable
class AsrBackend(Protocol):
    name: str
    model: str

    def transcribe(
        self,
        wav_path: Path,
        *,
        duration_ms: int,
        language: str | None = None,
        cancel: threading.Event | None = None,
    ) -> AsrResult:
        """Transcribe one 16 kHz mono WAV. See the module docstring for the contract."""
        ...


Script = Sequence[AsrWord] | Callable[[Path, int], Sequence[RawWord]]


class FakeAsr:
    """Test adapter: returns scripted words, or fails, without running a model.

    ``script`` is either a fixed list of :class:`AsrWord` (file-relative ms) or
    a callable ``(wav_path, duration_ms) -> [RawWord]``. Either goes through
    :func:`normalize_words` like a real backend's output would.
    """

    name = "fake"

    def __init__(self, script: Script = (), *, fail: str | None = None, model: str = "fake-1") -> None:
        self.model = model
        self._script = script
        self._fail = fail
        self.calls: list[tuple[Path, int, str | None]] = []

    def transcribe(
        self,
        wav_path: Path,
        *,
        duration_ms: int,
        language: str | None = None,
        cancel: threading.Event | None = None,
    ) -> AsrResult:
        self.calls.append((wav_path, duration_ms, language))
        if cancel is not None and cancel.is_set():
            raise Cancelled("asr cancelled")
        if self._fail is not None:
            raise AsrError(self._fail)
        if callable(self._script):
            raw = list(self._script(wav_path, duration_ms))
        else:
            raw = [RawWord(x.text, x.start_ms / 1000, x.end_ms / 1000, x.prob, x.joins_previous)
                   for x in self._script]
        # Both paths go through normalize_words, so the fake keeps the same
        # in-file, ordered contract a real adapter does.
        words = normalize_words(raw, duration_ms=duration_ms)
        return AsrResult(words=tuple(words), backend=self.name, model=self.model, language=language)


# --- whisper.cpp (W2-A2) ------------------------------------------------------

WHISPER_CPP_MODEL = "large-v3-turbo"
WHISPER_CPP_LANGUAGE = "en"
DTW_ENV = "CLIPSTUDIO_ASR_DTW"  # "0" turns DTW token timestamps off; default on


@dataclass(frozen=True, slots=True)
class WhisperToken:
    """One decoded whisper.cpp text token. Times are centiseconds from the file start."""

    data: bytes  # raw token bytes: a multi-byte character can be split across tokens
    t0: int
    t1: int
    t_dtw: int | None = None  # DTW time of the token's start; None when DTW is off
    p: float | None = None


@dataclass(frozen=True, slots=True)
class WhisperSegment:
    tokens: Sequence[WhisperToken]
    t1: int  # segment end, centiseconds


def words_from_tokens(segments: Sequence[WhisperSegment], *, dtw: bool = False) -> list[RawWord]:
    """Group whisper tokens into whole words (special tokens already removed).

    A token with a leading space, or the first token of a segment, starts a
    new word; any other token continues the word before it ("Hein" + "z" +
    "?"). Bytes are joined before decoding so a split character survives.
    The probability is the lowest token probability.

    Times without DTW: first token ``t0`` to last token ``t1``. With DTW: the
    word starts at its first token's ``t_dtw`` (``t0`` if that token has none)
    and ends where the next word in the segment starts; the segment's last
    word ends at the segment end (never before its start). DTW gives one time
    per token, so a word's end is the next word's start.
    """
    out: list[RawWord] = []
    for seg in segments:
        groups: list[list[WhisperToken]] = []
        for tok in seg.tokens:
            if groups and tok.data[:1] != b" ":
                groups[-1].append(tok)
            else:
                groups.append([tok])
        if not dtw:
            out.extend(_word(g, g[0].t0, g[-1].t1) for g in groups)
            continue
        starts = [g[0].t_dtw if g[0].t_dtw is not None and g[0].t_dtw >= 0 else g[0].t0 for g in groups]
        for k, g in enumerate(groups):
            end = starts[k + 1] if k + 1 < len(groups) else seg.t1
            out.append(_word(g, starts[k], max(end, starts[k])))
    return out


def _word(tokens: list[WhisperToken], start_cs: int, end_cs: int) -> RawWord:
    text = b"".join(t.data for t in tokens).decode("utf-8", errors="replace")
    probs = [t.p for t in tokens if t.p is not None]
    return RawWord(text=text, start_s=start_cs / 100, end_s=end_cs / 100, prob=min(probs) if probs else None)


def dtw_setting(environ: Mapping[str, str] | None = None) -> bool:
    """DTW token timestamps on unless ``CLIPSTUDIO_ASR_DTW`` is 0/false/off/no."""
    env = os.environ if environ is None else environ
    return env.get(DTW_ENV, "1").strip().lower() not in {"0", "false", "off", "no"}


class WhisperCppAsr:
    """whisper.cpp ``large-v3-turbo`` on Metal through pywhispercpp. English only.

    The model loads on first use and stays loaded; one transcription runs at a
    time (a whisper context is not thread-safe). Token timestamps are on, and
    with ``dtw`` (the default) whisper.cpp also aligns each token by dynamic
    time warping over the model's alignment heads. Words are built from tokens
    (:func:`words_from_tokens`), then cleaned by :func:`normalize_words`.
    """

    name = "whisper.cpp"

    def __init__(self, *, model: str = WHISPER_CPP_MODEL, dtw: bool = True, threads: int = 8) -> None:
        self.model = model
        self.language = WHISPER_CPP_LANGUAGE
        self.dtw = dtw
        self._threads = threads
        self._lock = threading.Lock()
        self._model: object | None = None

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> WhisperCppAsr:
        return cls(dtw=dtw_setting(environ))

    def identity(self) -> dict[str, object]:
        """What a cached transcript from this adapter depends on (docs/SPEC.md "Cache keys")."""
        return {"backend": self.name, "model": self.model, "language": self.language, "dtw": self.dtw}

    def _load(self):  # noqa: ANN202 (pywhispercpp is untyped)
        if self._model is None:
            import _pywhispercpp as pw
            from pywhispercpp.model import Model

            ctx: dict[str, object] = {"use_gpu": True}
            if self.dtw:
                if self.model != WHISPER_CPP_MODEL:
                    raise AsrError(f"no DTW alignment-head preset is wired for {self.model!r}")
                # DTW needs the attention weights, which flash attention does not keep.
                ctx.update(dtw_token_timestamps=True, flash_attn=False,
                           dtw_aheads_preset=pw.whisper_alignment_heads_preset.WHISPER_AHEADS_LARGE_V3_TURBO)
            self._model = Model(self.model, redirect_whispercpp_logs_to=None, n_threads=self._threads,
                                print_progress=False, print_realtime=False, token_timestamps=True,
                                language=self.language, context_params=ctx)
        return self._model

    def transcribe(
        self,
        wav_path: Path,
        *,
        duration_ms: int,
        language: str | None = None,
        cancel: threading.Event | None = None,
    ) -> AsrResult:
        if language not in (None, self.language):
            raise AsrError(f"{self.name} adapter is English only, asked for {language!r}")
        if cancel is not None and cancel.is_set():
            raise Cancelled("asr cancelled")
        with self._lock:
            try:
                m = self._load()
                m.transcribe(str(wav_path), abort_callback=(lambda: cancel.is_set()) if cancel else None)
                segments = self._segments(m)
            except AsrError:
                raise
            except Exception as e:  # the binding raises plain exceptions; never confuse them with silence
                raise AsrError(f"whisper.cpp failed: {type(e).__name__}: {e}") from e
        if cancel is not None and cancel.is_set():
            raise Cancelled("asr cancelled")
        words = normalize_words(words_from_tokens(segments, dtw=self.dtw), duration_ms=duration_ms)
        return AsrResult(words=tuple(words), backend=self.name, model=self.model, language=self.language)

    def _segments(self, m) -> list[WhisperSegment]:  # noqa: ANN001
        import _pywhispercpp as pw

        ctx = m._ctx
        eot = pw.whisper_token_eot(ctx)
        segments = []
        for i in range(pw.whisper_full_n_segments(ctx)):
            toks = []
            for j in range(pw.whisper_full_n_tokens(ctx, i)):
                d = pw.whisper_full_get_token_data(ctx, i, j)
                if d.id >= eot:  # [_BEG_], [_TT_n], etc.
                    continue
                toks.append(WhisperToken(data=pw.whisper_token_to_bytes(ctx, d.id), t0=d.t0, t1=d.t1,
                                         t_dtw=d.t_dtw if self.dtw and d.t_dtw >= 0 else None, p=float(d.p)))
            segments.append(WhisperSegment(tokens=toks, t1=pw.whisper_full_get_segment_t1(ctx, i)))
        return segments
