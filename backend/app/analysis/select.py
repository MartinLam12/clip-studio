"""Refine and select (docs/SPEC.md "Moment scoring", rows Transcribe, Refine, Select).

Pure and deterministic. Steps, on the canonical VOD timeline in integer ms:

1. **ASR windows** (:func:`asr_windows`, :func:`transcribe_candidates`).
   ASR runs only after ranking, and only on +-60 s around each candidate,
   clamped to the VOD, overlapping windows merged. No candidates means no
   ASR call at all.
2. **Boundaries** (:func:`boundaries`). From the transcript, per transcribed
   window: a *sentence* boundary follows a word ending in ``. ! ?`` (or an
   ellipsis); a *pause* boundary (the spec's "activity boundary", from speech
   activity) sits at a silence of at least :data:`PAUSE_MS` between words, or
   between a window edge and its first or last word. Joined tokens
   (``joins_previous``) count as one word. A start boundary sits up to
   :data:`LEAD_MS` before its word, an end boundary up to :data:`TAIL_MS`
   after, never more than half the gap to the neighbouring word.
3. **Refine** (:func:`refine`). Each edge may move at most +-15 s and must stay
   inside the candidate's transcribed window (its planned window if that
   window's ASR failed) and the VOD. Among all edge
   pairs that keep the peak inside and a length of 10-90 s, pick by: length
   in the 20-60 s default first, then the most edges on a boundary, then the
   smallest total move, then earliest. Edges with no boundary in reach stay
   where they are, or move just enough to reach the 20 s default length.
   No valid pair (VOD under 10 s) drops the candidate.
4. **Select** (:func:`select`). Drop clips that overlap an exclusion
   stretch (raid, BRB, no content; nothing detects these yet, so the list
   is empty by default). **Outro penalty** (W4-X1): a clip whose own words
   (those starting inside its refined interval) hold
   :data:`OUTRO_MIN_SIGNOFFS` or more sign-off phrases moves below every
   clip without them, keeping rank order within each group; it is not
   deleted. Then deduplicate again in that order: drop a clip with IoU >= 0.5
   against a kept clip, or (W4-X3, near-duplicates) more than
   :data:`MAX_OVERLAP_MS` of overlap with one. Keep up to 12, rerank 1..n.
   Never padded.
"""

from __future__ import annotations

import math
import os
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from app.analysis.score import DEDUP_IOU, Candidate, iou
from app.caption_words import Transcript, VodWord

__all__ = ["ASR_PAD_MS", "DEFAULT_SIGNOFF_PHRASES", "MAX_OVERLAP_ENV", "MAX_OVERLAP_MS", "OUTRO_MIN_SIGNOFFS",
           "SIGNOFF_ENV", "Boundary", "Selected", "asr_windows", "boundaries", "count_signoffs", "iou",
           "max_overlap_setting", "merge_windows", "overlap_ms", "refine", "select", "signoff_phrases_setting",
           "transcribe_candidates"]

ASR_PAD_MS = 60_000
SNAP_MS = 15_000
MIN_LEN_MS = 10_000
MAX_LEN_MS = 90_000
DEFAULT_MIN_LEN_MS = 20_000
DEFAULT_MAX_LEN_MS = 60_000
MAX_SELECTED = 12
PAUSE_MS = 700  # same gap that breaks a caption line
LEAD_MS = 150
TAIL_MS = 300
_SENTENCE_END = (".", "!", "?", "…")
_CLOSERS = "\"')]}»”’"

# W4-X1 outro penalty. Tuned on one VOD (2949545691); see docs/SPEC.md "Moment scoring > Select".
DEFAULT_SIGNOFF_PHRASES: tuple[str, ...] = (
    "thank you guys", "thanks for watching", "goodnight", "good night", "see you tomorrow", "see you guys",
    "ending the stream", "end the stream", "love you guys", "peace out", "raid")
OUTRO_MIN_SIGNOFFS = 2
SIGNOFF_ENV = "CLIPSTUDIO_SIGNOFF_PHRASES"  # comma-separated; set but empty turns the rule off
# W4-X3 near-duplicate rule: more overlap than this with a higher-ranked selected clip rejects a clip.
MAX_OVERLAP_MS = 5_000
MAX_OVERLAP_ENV = "CLIPSTUDIO_MAX_OVERLAP_S"  # seconds, >= 0; set but empty turns the rule off
_NON_WORD = re.compile(r"[^\w']+|(?<!\w)'|'(?!\w)")  # an apostrophe counts only inside a word ("y'all")


def _normalise(text: str) -> str:
    """Lower case, curly apostrophes made straight, every run of other non-word characters one space."""
    return " ".join(_NON_WORD.sub(" ", text.lower().replace("’", "'")).split())


def count_signoffs(text: str, phrases: Iterable[str] = DEFAULT_SIGNOFF_PHRASES) -> int:
    """Occurrences of the phrases in ``text``, whole words only, case and punctuation ignored."""
    padded = f" {_normalise(text)} "
    total = 0
    for p in phrases:
        n = _normalise(p)
        if n:
            total += len(re.findall(rf"(?<= ){re.escape(n)}(?= )", padded))
    return total


def signoff_phrases_setting(environ: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """The sign-off phrase list: :data:`DEFAULT_SIGNOFF_PHRASES` unless ``CLIPSTUDIO_SIGNOFF_PHRASES`` is set."""
    env = os.environ if environ is None else environ
    raw = env.get(SIGNOFF_ENV)
    if raw is None:
        return DEFAULT_SIGNOFF_PHRASES
    return tuple(n for n in (_normalise(p) for p in raw.split(",")) if n)


def max_overlap_setting(environ: Mapping[str, str] | None = None) -> int | None:
    """Near-duplicate overlap limit in ms: :data:`MAX_OVERLAP_MS` unless ``CLIPSTUDIO_MAX_OVERLAP_S`` is set.

    The variable holds seconds (a number >= 0). Set but empty means the rule
    is off (None). Anything else raises ``ValueError``."""
    env = os.environ if environ is None else environ
    raw = env.get(MAX_OVERLAP_ENV)
    if raw is None:
        return MAX_OVERLAP_MS
    if not raw.strip():
        return None
    try:
        seconds = float(raw)
    except ValueError:
        seconds = math.nan
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError(f"{MAX_OVERLAP_ENV} must be a number of seconds >= 0 or empty, got {raw!r}")
    return round(seconds * 1000)


def overlap_ms(a: tuple[int, int], b: tuple[int, int]) -> int:
    """Length of the intersection of two [start, end) intervals, 0 if they don't meet."""
    return max(0, min(a[1], b[1]) - max(a[0], b[0]))


# ------------------------------------------------------------- ASR windows

def merge_windows(intervals: list[tuple[int, int]], duration_ms: int | None,
                  pad_ms: int = ASR_PAD_MS) -> list[tuple[int, int]]:
    """±pad around each interval, clamped to the VOD, overlapping windows merged."""
    hi = duration_ms if duration_ms else None
    padded = sorted((max(0, a - pad_ms), min(hi, b + pad_ms) if hi else b + pad_ms) for a, b in intervals)
    out: list[list[int]] = []
    for a, b in padded:
        if b <= a:
            continue
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def asr_windows(candidates: Iterable[Candidate], duration_ms: int) -> list[tuple[int, int]]:
    """The only stretches ASR may run on: ±60 s around each candidate, merged, sorted by time."""
    return merge_windows([(c.start_ms, c.end_ms) for c in candidates], duration_ms)


def transcribe_candidates(candidates: Sequence[Candidate], duration_ms: int,
                          run_asr: Callable[[list[tuple[int, int]]], Transcript]) -> Transcript:
    """Pipeline step 4, after ranking: ASR on the candidate windows only.

    ``run_asr`` gets the sorted, merged windows (the transcribe stage's
    :class:`~app.pipeline.Transcriber`, once W2-A2 picks a backend). No
    candidates means no call. A transcript that covers anything outside the
    planned windows is a bug in the caller and raises ``ValueError``.
    """
    windows = asr_windows(candidates, duration_ms)
    if not windows:
        return Transcript(windows=(), words=())
    t = run_asr(windows)
    for w in (*t.windows, *t.failed):
        if not any(a <= w.start_ms and w.end_ms <= b for a, b in windows):
            raise ValueError(f"ASR returned window [{w.start_ms}, {w.end_ms}) outside the planned windows")
    return t


# -------------------------------------------------------------- boundaries

@dataclass(frozen=True, slots=True)
class Boundary:
    ms: int
    kind: str  # "sentence" or "pause"


def _ends_sentence(text: str) -> bool:
    return text.rstrip(_CLOSERS).endswith(_SENTENCE_END)


def _join(words: Sequence[VodWord]) -> list[tuple[str, int, int]]:
    out: list[tuple[str, int, int]] = []
    for w in words:
        if w.joins_previous and out:
            text, start, _ = out[-1]
            out[-1] = (text + w.text, start, w.end_ms)
        else:
            out.append((w.text, w.start_ms, w.end_ms))
    return out


def boundaries(transcript: Transcript) -> tuple[list[Boundary], list[Boundary]]:
    """(start boundaries, end boundaries), each sorted by time."""
    starts: list[Boundary] = []
    ends: list[Boundary] = []
    for win in transcript.windows:
        inside = [w for w in transcript.words
                  if win.start_ms <= w.start_ms and w.end_ms <= win.end_ms and w.start_ms < win.end_ms]
        words = _join(inside)
        for k, (text, start, end) in enumerate(words):
            prev_end = words[k - 1][2] if k else win.start_ms
            next_start = words[k + 1][1] if k + 1 < len(words) else win.end_ms
            gap_before, gap_after = start - prev_end, next_start - end
            after_sentence = k > 0 and _ends_sentence(words[k - 1][0])
            if after_sentence or gap_before >= PAUSE_MS:
                starts.append(Boundary(start - min(LEAD_MS, gap_before // 2),
                                       "sentence" if after_sentence else "pause"))
            sentence = _ends_sentence(text)
            # A sentence end at the window edge is still a boundary; the window
            # itself may cut speech, so a bare last word needs a real pause.
            if sentence or gap_after >= PAUSE_MS:
                ends.append(Boundary(end + min(TAIL_MS, gap_after // 2), "sentence" if sentence else "pause"))
    starts.sort(key=lambda b: b.ms)
    ends.sort(key=lambda b: b.ms)
    return starts, ends


# ------------------------------------------------------------------ refine

@dataclass(frozen=True)
class Selected:
    rank: int
    candidate_id: str
    start_ms: int
    end_ms: int
    peak_ms: int
    score: float
    start_kind: str  # "sentence", "pause" or "none" (edge not on a boundary)
    end_kind: str
    candidate_start_ms: int
    candidate_end_ms: int
    signoffs: int = 0  # sign-off phrases in the clip's words (W4-X1); OUTRO_MIN_SIGNOFFS or more ranks it last

    def to_json(self) -> dict[str, Any]:
        return {"rank": self.rank, "candidate_id": self.candidate_id, "start_ms": self.start_ms,
                "end_ms": self.end_ms, "peak_ms": self.peak_ms, "score": self.score,
                "start_kind": self.start_kind, "end_kind": self.end_kind,
                "candidate_start_ms": self.candidate_start_ms, "candidate_end_ms": self.candidate_end_ms,
                "signoffs": self.signoffs}


def refine(c: Candidate, transcript: Transcript, window: tuple[int, int], duration_ms: int,
           bounds: tuple[list[Boundary], list[Boundary]] | None = None) -> Selected | None:
    """Snap the candidate's edges to boundaries (see module docstring, step 3). None if no valid clip fits."""
    lo = max(0, window[0])
    hi = min(duration_ms, window[1])
    s_lo, s_hi = max(lo, c.start_ms - SNAP_MS), min(hi, c.start_ms + SNAP_MS)
    e_lo, e_hi = max(lo, c.end_ms - SNAP_MS), min(hi, c.end_ms + SNAP_MS)
    if s_lo > s_hi or e_lo > e_hi:
        return None
    starts, ends = bounds if bounds is not None else boundaries(transcript)

    def clamp(x: int, a: int, b: int) -> int:
        return min(max(x, a), b)

    s_opts: dict[int, str] = {b.ms: b.kind for b in starts if s_lo <= b.ms <= s_hi}
    e_opts: dict[int, str] = {b.ms: b.kind for b in ends if e_lo <= b.ms <= e_hi}
    s_base = sorted(set(s_opts) | {clamp(c.start_ms, s_lo, s_hi)})
    e_base = sorted(set(e_opts) | {clamp(c.end_ms, e_lo, e_hi)})
    # Free positions that just reach the default minimum length from the other edge.
    s_all = set(s_base) | {clamp(e - DEFAULT_MIN_LEN_MS, s_lo, s_hi) for e in e_base}
    e_all = set(e_base) | {clamp(s + DEFAULT_MIN_LEN_MS, e_lo, e_hi) for s in s_base}

    best: tuple | None = None
    for s in sorted(s_all):
        if s > c.peak_ms:
            continue
        for e in sorted(e_all):
            length = e - s
            if e < c.peak_ms or not MIN_LEN_MS <= length <= MAX_LEN_MS:
                continue
            key = (not DEFAULT_MIN_LEN_MS <= length <= DEFAULT_MAX_LEN_MS,
                   -((s in s_opts) + (e in e_opts)),
                   abs(s - c.start_ms) + abs(e - c.end_ms), s, e)
            if best is None or key < best:
                best = key
    if best is None:
        return None
    s, e = best[3], best[4]
    return Selected(c.rank, c.id, s, e, c.peak_ms, c.score, s_opts.get(s, "none"), e_opts.get(e, "none"),
                    c.start_ms, c.end_ms)


# ------------------------------------------------------------------ select

def _excluded(s: int, e: int, exclusions: Sequence[tuple[int, int]]) -> bool:
    return any(a < e and s < b for a, b in exclusions)


def _window_for(c: Candidate, planned: Sequence[tuple[int, int]],
                transcript: Transcript) -> tuple[int, int] | None:
    """The transcribed window holding the candidate, cut to its planned window.

    Without one (the window's ASR failed), the planned window: no boundary
    exists there, so edges move only to reach the default length."""
    plan = next((w for w in planned if w[0] <= c.start_ms and c.end_ms <= w[1]), None)
    if plan is None:
        return None
    for w in transcript.windows:
        if w.start_ms < c.end_ms and c.start_ms < w.end_ms:
            return max(plan[0], w.start_ms), min(plan[1], w.end_ms)
    return plan


def _clip_text(words: Sequence[tuple[str, int, int]], start_ms: int, end_ms: int) -> str:
    """The clip's words (those starting inside it), from :func:`_join` output."""
    return " ".join(text for text, s, _ in words if start_ms <= s < end_ms)


def select(candidates: Iterable[Candidate], transcript: Transcript, duration_ms: int, *,
           exclusions: Sequence[tuple[int, int]] = (), max_selected: int = MAX_SELECTED,
           signoff_phrases: Iterable[str] = DEFAULT_SIGNOFF_PHRASES,
           max_overlap_ms: int | None = MAX_OVERLAP_MS) -> list[Selected]:
    """Refine every candidate, drop excluded ones, rank outros last, deduplicate again, keep up to ``max_selected``.

    The second deduplication rejects a clip with IoU >= 0.5 against, or more
    than ``max_overlap_ms`` of overlap with, any clip already kept (W4-X3;
    None turns the overlap rule off)."""
    if isinstance(max_selected, bool) or not isinstance(max_selected, int) or not 0 <= max_selected <= MAX_SELECTED:
        raise ValueError(f"max_selected must be 0-{MAX_SELECTED}")
    if max_overlap_ms is not None and (isinstance(max_overlap_ms, bool) or not isinstance(max_overlap_ms, int)
                                       or max_overlap_ms < 0):
        raise ValueError("max_overlap_ms must be an int >= 0 or None")
    phrases = tuple(signoff_phrases)
    cands = sorted(candidates, key=lambda c: (c.rank, -c.score, c.peak_ms, c.start_ms, c.end_ms))
    windows = asr_windows(cands, duration_ms)
    bounds = boundaries(transcript)
    joined = [w for win in transcript.windows  # joined per window, as boundaries() does
              for w in _join([x for x in transcript.words if win.start_ms <= x.start_ms < win.end_ms])
              ] if phrases else []
    refined: list[Selected] = []
    for c in cands:
        win = _window_for(c, windows, transcript)
        if win is None:
            continue
        r = refine(c, transcript, win, duration_ms, bounds)
        if r is None or _excluded(r.start_ms, r.end_ms, exclusions):
            continue
        n = count_signoffs(_clip_text(joined, r.start_ms, r.end_ms), phrases) if phrases else 0
        refined.append(replace(r, signoffs=n))
    # Stable: rank order kept within the clips without, and within those with, enough sign-offs.
    refined.sort(key=lambda r: r.signoffs >= OUTRO_MIN_SIGNOFFS)
    kept: list[Selected] = []
    for r in refined:
        if len(kept) >= max_selected:
            break
        span = (r.start_ms, r.end_ms)
        if all(iou(span, (k.start_ms, k.end_ms)) < DEDUP_IOU
               and (max_overlap_ms is None or overlap_ms(span, (k.start_ms, k.end_ms)) <= max_overlap_ms)
               for k in kept):
            kept.append(r)
    return [replace(r, rank=i) for i, r in enumerate(kept, 1)]
