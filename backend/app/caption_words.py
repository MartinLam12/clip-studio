"""Transcript words -> ClipSpec caption words (docs/SPEC.md "Layout and visual style > Captions").

The packager calls :func:`build_caption_words` with the clip's segments and the
transcript of the ASR windows. Everything here is in integer milliseconds on
the canonical VOD timeline until the last step, which rebases each word onto
the segment it falls in (ClipSpec captions are segment offsets).

Rules
-----
* A word is intersected with each segment it overlaps and rebased to that
  segment's start; a word inside a cut is dropped. A zero-length word gets
  1 ms (the ASS compiler then shows it for one frame) if that fits in its
  segment.
* Tokens marked ``joins_previous`` (``"502"`` + ``",000"``) are joined into one
  word before mapping, so a line never shows ``502 ,000``.
* No words are ever invented. The outcome carries at most one warning, and
  the three cases stay distinguishable (T19):

  - ``no_speech``: every part of the clip was transcribed and nothing was said.
  - ``asr_failed``: no part of the clip has a transcript. No captions.
  - ``asr_partial``: some of the clip has a transcript, some does not. The
    words that exist are kept.

  For the last two, ``detail`` quotes the errors of the failed windows that
  overlap the clip, or says the clip was outside every transcribed window
  (a caller bug, still never reported as silence).

The caller renders without captions in the first two cases; that is not an
error.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.analysis.asr import AsrResult
from app.schemas import Segment, Word

NO_SPEECH = "no_speech"
ASR_FAILED = "asr_failed"
ASR_PARTIAL = "asr_partial"

MESSAGES = {
    NO_SPEECH: "No speech found in this clip, so it has no captions.",
    ASR_FAILED: "Transcription failed for this clip, so it has no captions.",
    ASR_PARTIAL: "Part of this clip could not be transcribed; captions may be missing there.",
}
MAX_WORD_TEXT = 100  # schemas.Word.text
MAX_DETAIL = 300


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class Window(_Frozen):
    """A transcribed stretch of the VOD, half-open ``[start_ms, end_ms)``."""

    start_ms: int = Field(ge=0)
    end_ms: int

    @field_validator("end_ms")
    @classmethod
    def _has_length(cls, end: int, info) -> int:
        start = info.data.get("start_ms")
        if start is not None and end <= start:
            raise ValueError(f"end_ms must be > start_ms ({start})")
        return end


class VodWord(_Frozen):
    """A transcript word in VOD time."""

    text: str = Field(min_length=1)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    joins_previous: bool = False

    @model_validator(mode="after")
    def _ordered(self) -> VodWord:
        if self.end_ms < self.start_ms:
            raise ValueError("end_ms is before start_ms")
        return self


class FailedWindow(Window):
    """A window whose ASR call failed, with the backend's message."""

    error: str = Field(max_length=2_000)


def _check_sorted(windows: Sequence[Window], name: str) -> None:
    for i, (a, b) in enumerate(zip(windows, windows[1:])):
        if b.start_ms < a.start_ms:
            raise ValueError(f"{name}[{i + 1}] is out of order")
        if b.start_ms < a.end_ms:
            raise ValueError(f"{name}[{i + 1}] overlaps {name}[{i}]")


class Transcript(BaseModel):
    """The words of every successfully transcribed window, plus the windows that failed.

    Windows are sorted and do not overlap (overlapping ASR windows are merged
    before transcription), and no failed window overlaps a transcribed one.
    Each word lies inside a transcribed window; words are sorted and do not
    overlap.
    """

    # Not strict, so lists are accepted for the tuples; the items stay strict.
    model_config = ConfigDict(frozen=True, extra="forbid")

    windows: tuple[Window, ...]
    words: tuple[VodWord, ...]
    failed: tuple[FailedWindow, ...] = ()

    @model_validator(mode="after")
    def _consistent(self) -> Transcript:
        _check_sorted(self.windows, "windows")
        _check_sorted(self.failed, "failed")
        for i, f in enumerate(self.failed):
            if any(w.start_ms < f.end_ms and f.start_ms < w.end_ms for w in self.windows):
                raise ValueError(f"failed[{i}] overlaps a transcribed window")
        for i, (a, b) in enumerate(zip(self.words, self.words[1:])):
            if b.start_ms < a.end_ms or b.start_ms < a.start_ms:
                raise ValueError(f"words[{i + 1}] is out of order or overlaps words[{i}]")
        prev_window = None
        for i, word in enumerate(self.words):
            k = self._window_of(word)
            if k is None:
                raise ValueError(f"words[{i}] is not inside any window")
            if word.joins_previous and k != prev_window:
                raise ValueError(f"words[{i}] is the first word of its window and cannot join a previous word")
            prev_window = k
        return self

    def _window_of(self, word: VodWord) -> int | None:
        for k, win in enumerate(self.windows):
            if win.start_ms <= word.start_ms and word.end_ms <= win.end_ms and word.start_ms < win.end_ms:
                return k
        return None

    @classmethod
    def from_windows(cls, results: Iterable[tuple[int, int, AsrResult]], *,
                     failed: Iterable[tuple[int, int, str]] = ()) -> Transcript:
        """Build from ``(window_start_ms, window_end_ms, result)`` per transcribed window
        and ``(window_start_ms, window_end_ms, error)`` per failed one.

        ASR results are relative to their window file; this moves them to VOD
        time. The audio file can run a few ms past the window (audio frame
        rounding), so words are clipped to the window; a word starting at or
        after its end is dropped, and a token after a dropped word never joins.
        """
        windows, words = [], []
        for start, end, result in sorted(results, key=lambda r: r[0]):
            windows.append(Window(start_ms=start, end_ms=end))
            prev_kept = False
            for w in result.words:
                s, e = start + w.start_ms, min(start + w.end_ms, end)
                if s >= end:
                    prev_kept = False
                    continue
                words.append(VodWord(text=w.text, start_ms=s, end_ms=e,
                                     joins_previous=w.joins_previous and prev_kept))
                prev_kept = True
        bad = [FailedWindow(start_ms=a, end_ms=b, error=str(msg)[:2_000])
               for a, b, msg in sorted(failed, key=lambda r: r[0])]
        return cls(windows=tuple(windows), words=tuple(words), failed=tuple(bad))


@dataclass(frozen=True, slots=True)
class CaptionWarning:
    code: str
    message: str
    detail: str | None = None

    def as_json(self) -> dict[str, str]:
        out = {"code": self.code, "message": self.message}
        if self.detail:
            out["detail"] = self.detail
        return out


@dataclass(frozen=True, slots=True)
class CaptionWords:
    words: tuple[Word, ...]
    warnings: tuple[CaptionWarning, ...]

    def word_dicts(self) -> list[dict]:
        return [w.model_dump() for w in self.words]


def _join_tokens(words: Sequence[VodWord]) -> list[tuple[str, int, int]]:
    out: list[tuple[str, int, int]] = []
    for w in words:
        if w.joins_previous and out:
            text, start, _ = out[-1]
            out[-1] = (text + w.text, start, w.end_ms)
        else:
            out.append((w.text, w.start_ms, w.end_ms))
    return out


def _uncovered_ms(seg: Segment, windows: Sequence[Window]) -> int:
    """How much of the segment no window covers."""
    covered, cursor = 0, seg.source_in_ms
    for win in windows:  # sorted, non-overlapping
        a, b = max(win.start_ms, cursor), min(win.end_ms, seg.source_out_ms)
        if b > a:
            covered += b - a
            cursor = b
    return (seg.source_out_ms - seg.source_in_ms) - covered


def build_caption_words(segments: Sequence[Segment], transcript: Transcript) -> CaptionWords:
    """Caption words for a clip made of ``segments`` (in output order), plus at most one warning."""
    words: list[Word] = []
    joined = _join_tokens(transcript.words)
    for seg in segments:
        lo, hi = seg.source_in_ms, seg.source_out_ms
        for text, start, end in joined:
            end = max(end, start + 1)  # a zero-length word still shows for a frame
            a, b = max(start, lo), min(end, hi)
            if b > a:
                words.append(Word(segment_id=seg.id, start_offset_ms=a - lo, end_offset_ms=b - lo,
                                  text=text[:MAX_WORD_TEXT]))

    total = sum(s.source_out_ms - s.source_in_ms for s in segments)
    uncovered = sum(_uncovered_ms(s, transcript.windows) for s in segments)
    if uncovered >= total:
        code = ASR_FAILED
    elif uncovered > 0:
        code = ASR_PARTIAL
    elif not words:
        code = NO_SPEECH
    else:
        code = None

    warnings: tuple[CaptionWarning, ...] = ()
    if code is not None:
        detail = _detail(segments, transcript) if code != NO_SPEECH else None
        warnings = (CaptionWarning(code, MESSAGES[code], detail),)
    return CaptionWords(words=tuple(words), warnings=warnings)


def _detail(segments: Sequence[Segment], transcript: Transcript) -> str:
    """Why part of the clip has no transcript: the errors of failed windows it overlaps."""
    errors: list[str] = []
    for f in transcript.failed:
        if any(f.start_ms < s.source_out_ms and s.source_in_ms < f.end_ms for s in segments):
            if f.error not in errors:
                errors.append(f.error)
    if not errors:
        return "Not inside any transcribed window."
    return "; ".join(errors)[:MAX_DETAIL]
