"""Rank: fuse signals, find events, deduplicate (docs/SPEC.md "Moment scoring").

Pure and deterministic. Input is :class:`~app.analysis.signals.Signals`
(normalized, chat already shifted); output is up to 20 candidates. Zero is a
valid result and nothing is ever padded.

Steps, all on the canonical VOD timeline in integer milliseconds:

1. **Fuse** (rule "Fuse" and "Fusion fix"). Per bin i, ``A_i`` is the set of
   signals that are active, valid at i and have weight > 0. Then
   ``f_i = sum(w_k z_k,i) / sqrt(sum(w_k^2))`` over ``A_i``. Empty ``A_i``
   means no score (masked), so all-zero weights give no candidates and never
   divide by zero.
2. **Group z-score** ("Fusion fix", last paragraph). Real audio and chat are
   correlated at peaks, so bins with both signals score about sqrt(2) higher
   than audio-only bins and T25 fails with the bare rule. As the spec directs,
   the fused series is z-scored separately within each availability group
   (bins sharing the same ``A_i``). A group smaller than
   :data:`MIN_GROUP_BINS` (for example the 3-bin chat-lag tail) is too small
   for a stable mean and sigma and keeps its sqrt-rule value, unless it is
   the largest group (short VODs). A z-scored constant group (sigma < 1e-8)
   is masked.
3. **Find events** (rule "Find events"). Window score at bin i is the average
   of valid fused bins over a centred 30 s window: bins i-3..i+3, the two end
   bins at half weight (each is half inside), every bin also scaled by its
   duration weight. Needs valid weight >= half the window (15 s) and a valid
   bin i itself. Bins outside the VOD count as invalid. Local
   maxima (plateaus count once, at their middle) with score >= 1.0 become
   peaks. Peak time is the centre of the bin's covered span. Candidate =
   peak +- 15 s, each edge clamped to [0, duration].
4. **Sort and deduplicate** (rule "Deduplicate"). Score descending, then
   earlier peak. Greedy: drop any interval with temporal IoU >= 0.5 against
   a kept one. Keep up to 20.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

import numpy as np

from app.analysis.signals import BIN_MS, MIN_SIGMA, Series, Signals, bin_weights

SIGNAL_NAMES = ("audio", "chat")
DEFAULT_WEIGHTS: dict[str, float] = {"audio": 1.0, "chat": 1.0}
DEFAULT_THRESHOLD = 1.0
MAX_CANDIDATES = 20
WINDOW_MS = 30_000
HALF_CANDIDATE_MS = 15_000
DEDUP_IOU = 0.5
MIN_GROUP_BINS = 60  # 5 min; see module docstring step 2
SCORE_DECIMALS = 9  # rounding makes equal inputs tie exactly (T29)

# Kernel for the 30 s window centred on a bin centre: offsets -3..3, the end
# bins half inside. Total weight 6 bins = 30 s.
_HALF = WINDOW_MS // BIN_MS // 2  # 3
_KERNEL = [(d, 0.5 if abs(d) == _HALF else 1.0) for d in range(-_HALF, _HALF + 1)]
_KERNEL_TOTAL = sum(k for _, k in _KERNEL)  # 6.0


@dataclass(frozen=True)
class Candidate:
    rank: int  # 1-based, after deduplication
    start_ms: int
    end_ms: int
    peak_ms: int
    score: float

    @property
    def id(self) -> str:
        return f"cand_{self.peak_ms}"

    def to_json(self) -> dict[str, Any]:
        return {"id": self.id, "rank": self.rank, "start_ms": self.start_ms, "end_ms": self.end_ms,
                "peak_ms": self.peak_ms, "score": self.score}


# ------------------------------------------------------------------ fuse

def check_weights(weights: Mapping[str, float] | None) -> dict[str, float]:
    if weights is None:
        return dict(DEFAULT_WEIGHTS)
    unknown = set(weights) - set(SIGNAL_NAMES)
    if unknown:
        raise ValueError(f"unknown signal weight(s): {sorted(unknown)}")
    out: dict[str, float] = {}
    for name in SIGNAL_NAMES:
        w = weights.get(name, 0.0)
        if isinstance(w, bool) or not isinstance(w, (int, float)) or not math.isfinite(w) or w < 0:
            raise ValueError(f"weight for {name} must be a finite number >= 0, got {w!r}")
        out[name] = float(w)
    return out


def _series(signals: Signals) -> list[Series]:
    return [signals.audio, signals.chat]


def fuse(signals: Signals, weights: Mapping[str, float] | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """sqrt(sum w^2) fusion. Returns (values, mask, group) where ``group`` is a
    bitmask per bin of the signals in ``A_i`` (bit k = SIGNAL_NAMES[k])."""
    w = check_weights(weights)
    n = signals.n_bins
    num = np.zeros(n)
    den = np.zeros(n)
    group = np.zeros(n, dtype=np.int64)
    for k, s in enumerate(_series(signals)):
        wk = w[s.name]
        if wk == 0.0 or not s.active:
            continue
        avail = s.mask
        num = num + np.where(avail, wk * s.values, 0.0)
        den = den + np.where(avail, wk * wk, 0.0)
        group = group | np.where(avail, 1 << k, 0)
    mask = den > 0
    values = np.divide(num, np.sqrt(den), out=np.zeros(n), where=mask)
    return values, mask, group


def zscore_by_group(values: np.ndarray, mask: np.ndarray, group: np.ndarray,
                    min_group_bins: int = MIN_GROUP_BINS) -> tuple[np.ndarray, np.ndarray]:
    """Z-score fused values within each availability group (spec "Fusion fix")."""
    out = values.astype(float).copy()
    out_mask = mask.copy()
    groups = sorted(set(group[mask].tolist()))
    sizes = {g: int((mask & (group == g)).sum()) for g in groups}
    largest = max(sizes.values(), default=0)
    for g in groups:
        sel = mask & (group == g)
        if sizes[g] < min_group_bins and sizes[g] < largest:
            continue  # too small for stable statistics: keep the sqrt-rule value
        x = values[sel]
        sigma = float(x.std())
        if not math.isfinite(sigma) or sigma < MIN_SIGMA:
            out_mask[sel] = False
            out[sel] = 0.0
            continue
        out[sel] = (x - float(x.mean())) / sigma
    return np.where(out_mask, out, 0.0), out_mask


# ----------------------------------------------------------- find events

def window_scores(values: np.ndarray, mask: np.ndarray, duration_ms: int) -> tuple[np.ndarray, np.ndarray]:
    """Average of valid bins over the centred 30 s window; masked below half
    coverage, and where the bin itself has no score (a peak never sits in a gap)."""
    n = len(values)
    bw = bin_weights(duration_ms)
    if len(bw) != n:
        raise ValueError("values do not match the VOD's bin count")
    wv = np.where(mask, values * bw, 0.0)
    wm = np.where(mask, bw, 0.0)
    num = np.zeros(n)
    den = np.zeros(n)
    for d, k in _KERNEL:  # fixed order: deterministic float sums
        if abs(d) >= n:
            continue
        if d >= 0:
            num[: n - d] += k * wv[d:]
            den[: n - d] += k * wm[d:]
        else:
            num[-d:] += k * wv[: n + d]
            den[-d:] += k * wm[: n + d]
    ok = mask & (den >= _KERNEL_TOTAL / 2 - 1e-12)
    score = np.divide(num, den, out=np.zeros(n), where=den > 0)
    score = np.round(score, SCORE_DECIMALS)
    return np.where(ok, score, 0.0), ok


def local_maxima(score: np.ndarray, mask: np.ndarray, threshold: float) -> list[int]:
    """Bins that are local maxima with score >= threshold. A flat run counts
    once, at its middle (left-middle when even). Masked neighbours and the
    VOD edges count as lower."""
    n = len(score)
    peaks: list[int] = []
    i = 0
    while i < n:
        if not mask[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and mask[j + 1] and score[j + 1] == score[i]:
            j += 1
        left_lower = i == 0 or not mask[i - 1] or score[i - 1] < score[i]
        right_lower = j == n - 1 or not mask[j + 1] or score[j + 1] < score[i]
        if left_lower and right_lower and score[i] >= threshold:
            peaks.append(i + (j - i) // 2)
        i = j + 1
    return peaks


def bin_centre_ms(i: int, duration_ms: int) -> int:
    start = i * BIN_MS
    end = min(start + BIN_MS, duration_ms)
    return (start + end) // 2


# ----------------------------------------------------------- deduplicate

def iou(a: tuple[int, int], b: tuple[int, int]) -> float:
    inter = max(0, min(a[1], b[1]) - max(a[0], b[0]))
    union = max(a[1], b[1]) - min(a[0], b[0])
    return inter / union if union > 0 else 0.0


def deduplicate(cands: Iterable[Candidate], limit: int = MAX_CANDIDATES) -> list[Candidate]:
    """Sort by score desc, then earlier peak; greedily drop IoU >= 0.5; keep up to ``limit``; rerank 1..n."""
    kept: list[Candidate] = []
    for c in sorted(cands, key=lambda c: (-c.score, c.peak_ms, c.start_ms, c.end_ms)):
        if len(kept) >= limit:
            break
        if all(iou((c.start_ms, c.end_ms), (k.start_ms, k.end_ms)) < DEDUP_IOU for k in kept):
            kept.append(c)
    return [Candidate(r, c.start_ms, c.end_ms, c.peak_ms, c.score) for r, c in enumerate(kept, 1)]


# ------------------------------------------------------------------ rank

def rank(signals: Signals, weights: Mapping[str, float] | None = None, *,
         threshold: float = DEFAULT_THRESHOLD, max_candidates: int = MAX_CANDIDATES,
         group_zscore: bool = True) -> list[Candidate]:
    """Up to ``max_candidates`` events above ``threshold``. May be empty.

    The threshold applies to window scores of the group-z-scored fused series.
    ``group_zscore=False`` gives the bare sqrt-rule fusion (for W3-EVAL
    comparisons on real VODs)."""
    if not math.isfinite(threshold):
        raise ValueError("threshold must be finite")
    if isinstance(max_candidates, bool) or not isinstance(max_candidates, int) or not 0 <= max_candidates <= MAX_CANDIDATES:
        raise ValueError(f"max_candidates must be 0-{MAX_CANDIDATES}")
    values, mask, group = fuse(signals, weights)
    if not mask.any():
        return []
    if group_zscore:
        values, mask = zscore_by_group(values, mask, group)
    score, ok = window_scores(values, mask, signals.duration_ms)
    d = signals.duration_ms
    cands = []
    for i in local_maxima(score, ok, threshold):
        peak = bin_centre_ms(i, d)
        cands.append(Candidate(0, max(0, peak - HALF_CANDIDATE_MS), min(d, peak + HALF_CANDIDATE_MS),
                               peak, float(score[i])))
    return deduplicate(cands, max_candidates)
