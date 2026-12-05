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
import threading
from collections.abc import Callable, Iterable, Sequence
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
