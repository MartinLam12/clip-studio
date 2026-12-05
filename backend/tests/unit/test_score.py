"""W3-S2: fusion, event finding, deduplication (docs/SPEC.md "Moment scoring").

T24 (ranking half): all weights 0, or constant signals -> no candidates, no division by zero.
T25: chat missing for half the VOD; share of picks in that half matches the planted share.
T27: all peaks below threshold -> zero candidates, nothing padded.
T28: overlapping intervals (IoU >= 0.5) suppressed; close-but-separate kept.
T29: tied scores -> same order every run (earlier first).
"""

from __future__ import annotations

import math
import warnings

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.analysis import score as sc
from app.analysis import signals as sig
from app.analysis.score import Candidate
from app.analysis.signals import BIN_MS, Series, Signals

H = 3600_000


def mk(duration_ms: int, audio=None, chat=None, audio_mask=None, chat_mask=None) -> Signals:
    """Signals from raw z arrays. ``None`` = source unavailable."""
    n = sig.bin_count(duration_ms)

    def one(name, z, m):
        if z is None:
            return Series(name, np.zeros(n), np.zeros(n, bool), active=False, available=False)
        z = np.asarray(z, dtype=float)
        m = np.ones(n, bool) if m is None else np.asarray(m, bool)
        return Series(name, np.where(m, z, 0.0), m, active=bool(m.any()))

    return Signals(duration_ms, 15_000, one("audio", audio, audio_mask), one("chat", chat, chat_mask))


def bump(n: int, centre: int, height: float, width: int = 1) -> np.ndarray:
    z = np.zeros(n)
    z[max(0, centre - width): centre + width + 1] = height
    return z


@pytest.fixture(autouse=True)
def _numpy_warnings_are_errors():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with np.errstate(all="raise"):
            yield


# ------------------------------------------------------------------ fuse

def test_fusion_uses_root_sum_of_squared_weights() -> None:
    s = mk(20_000, audio=[1.0, 2.0, 0.0, 3.0], chat=[1.0, 0.0, 4.0, 0.0],
           chat_mask=[True, True, True, False])
    v, m, g = sc.fuse(s, {"audio": 1.0, "chat": 2.0})
    assert m.all()
    assert v[0] == pytest.approx((1 + 2) / math.sqrt(5))
    assert v[1] == pytest.approx(2 / math.sqrt(5))
    assert v[2] == pytest.approx(8 / math.sqrt(5))
    assert v[3] == pytest.approx(3.0)  # only audio available there: divide by sqrt(1)
    assert g.tolist() == [3, 3, 3, 1]


def test_fusion_unit_spread_for_independent_signals() -> None:
    rng = np.random.default_rng(1)
    a, c = rng.standard_normal(20_000), rng.standard_normal(20_000)
    v, _, _ = sc.fuse(mk(20_000 * BIN_MS, audio=a, chat=c))
    assert float(v.std()) == pytest.approx(1.0, abs=0.03)


def test_no_available_signal_means_no_score() -> None:
    s = mk(15_000, audio=[1, 2, 3], chat=None, audio_mask=[True, False, True])
    v, m, _ = sc.fuse(s)
    assert m.tolist() == [True, False, True]
    assert v[1] == 0.0


def test_zero_weight_signal_is_left_out_of_the_denominator() -> None:
    s = mk(10_000, audio=[2.0, 2.0], chat=[4.0, 4.0])
    v, m, g = sc.fuse(s, {"audio": 1.0, "chat": 0.0})
    assert v.tolist() == [2.0, 2.0] and m.all() and g.tolist() == [1, 1]


@pytest.mark.parametrize("bad", [{"audio": -1.0}, {"audio": float("nan")}, {"audio": float("inf")},
                                 {"speech": 1.0}, {"audio": True}, {"audio": "1"}])
def test_bad_weights_rejected(bad) -> None:
    with pytest.raises(ValueError):
        sc.check_weights(bad)


def test_missing_weight_key_means_zero() -> None:
    assert sc.check_weights({"audio": 2}) == {"audio": 2.0, "chat": 0.0}


# ---------------------------------------------------------------- T24

def test_t24_all_weights_zero_gives_no_candidates() -> None:
    n = 720
    s = mk(n * BIN_MS, audio=bump(n, 100, 5.0), chat=bump(n, 100, 5.0))
    assert sc.rank(s, {"audio": 0, "chat": 0}) == []
    assert sc.rank(s, {}) == []


def test_t24_constant_signals_end_to_end_give_no_candidates() -> None:
    d = 3600_000
    n = sig.bin_count(d)
    s = sig.compute_signals(d, audio_db=np.full(n, -20.0), chat_times_ms=list(range(0, d, 1000)))
    assert not s.audio.active and not s.chat.active
    assert sc.rank(s) == []


def test_t24_no_sources_gives_no_candidates() -> None:
    s = sig.compute_signals(600_000, audio_db=None, chat_times_ms=None)
    assert sc.rank(s) == []


def test_constant_fused_group_is_masked() -> None:
    v, m = sc.zscore_by_group(np.full(100, 2.0), np.ones(100, bool), np.full(100, 3))
    assert not m.any() and (v == 0).all()


# ---------------------------------------------------------------- T25

def _t25_vod(seed: int) -> tuple[Signals, list[int], int]:
    """2 h VOD. A shared latent 'excitement' drives both signals (correlated
    at peaks, as in real VODs). 40 peaks planted evenly, the same set of
    heights in each half. Chat is missing for the second half."""
    rng = np.random.default_rng(seed)
    n = 1440
    half = n // 2
    latent = rng.standard_normal(n) * 0.8
    heights = rng.uniform(3.0, 4.5, 20)
    planted = []
    for h_idx, centre in enumerate(range(18, half, 36)):
        for base, order in ((0, rng.permutation(20)), (half, rng.permutation(20))):
            c = base + centre
            latent += bump(n, c, heights[order[h_idx]], width=1)
            planted.append(c)
    audio = latent + rng.standard_normal(n) * 0.4
    chat = latent + rng.standard_normal(n) * 0.4
    chat_mask = np.arange(n) < half
    return mk(n * BIN_MS, audio=audio, chat=chat, chat_mask=chat_mask), planted, half * BIN_MS


T25_SEEDS = range(20)


def _t25_pooled_share(group_zscore: bool = True) -> tuple[float, float]:
    """Pooled over seeds: 40 near-equal peaks for 20 slots make any single
    VOD a coin flip per peak (binomial sd ~0.11), so one seed cannot measure
    a bias of 10 points; 20 VODs (400 picks) can (sd ~0.025)."""
    picked = in_missing = planted_n = planted_missing = 0
    for seed in T25_SEEDS:
        s, planted, half_ms = _t25_vod(seed)
        picks = sc.rank(s, group_zscore=group_zscore)
        assert len(picks) == 20
        picked += len(picks)
        in_missing += sum(c.peak_ms >= half_ms for c in picks)
        planted_n += len(planted)
        planted_missing += sum(p * BIN_MS >= half_ms for p in planted)
    return in_missing / picked, planted_missing / planted_n


def test_t25_missing_chat_half_gets_its_planted_share() -> None:
    share, planted_share = _t25_pooled_share()
    assert planted_share == 0.5
    assert abs(share - planted_share) <= 0.10, (share, planted_share)


def test_t25_bare_sqrt_rule_is_biased_which_is_why_groups_are_zscored() -> None:
    """Documents the spec's fallback: without per-group z-scores, correlated
    peaks with both signals outscore audio-only ones and T25 fails."""
    share, planted_share = _t25_pooled_share(group_zscore=False)
    assert planted_share - share > 0.15


def test_small_group_keeps_sqrt_rule_value() -> None:
    v = np.array([1.0] * 100 + [7.0, 8.0, 9.0])
    g = np.array([3] * 100 + [1] * 3)
    out, m = sc.zscore_by_group(np.where(np.arange(103) < 100, np.sin(np.arange(103)), v), np.ones(103, bool), g)
    assert out[100:].tolist() == [7.0, 8.0, 9.0]
    assert m.all()


def test_largest_group_is_zscored_even_when_small() -> None:
    # 3-minute VOD with chat: 33 bins with both signals, 3-bin chat-lag tail.
    v = np.concatenate([np.arange(33.0), [7.0, 8.0, 9.0]])
    g = np.array([3] * 33 + [1] * 3)
    out, m = sc.zscore_by_group(v, np.ones(36, bool), g)
    assert out[:33].mean() == pytest.approx(0.0, abs=1e-12)
    assert out[:33].std() == pytest.approx(1.0)
    assert out[33:].tolist() == [7.0, 8.0, 9.0]


# ---------------------------------------------------------- find events

def test_window_is_centred_and_half_weights_ends() -> None:
    n = 20
    z = np.zeros(n)
    z[10] = 6.0
    score, ok = sc.window_scores(z, np.ones(n, bool), n * BIN_MS)
    assert ok.all()
    assert score[10] == pytest.approx(1.0)
    assert score[7] == pytest.approx(0.5) and score[13] == pytest.approx(0.5)
    assert score[6] == 0.0 and score[14] == 0.0


def test_window_averages_valid_bins_only_and_needs_half() -> None:
    n = 20
    z = np.full(n, 2.0)
    mask = np.ones(n, bool)
    mask[5:10] = False
    score, ok = sc.window_scores(z, mask, n * BIN_MS)
    assert score[ok].tolist() == pytest.approx([2.0] * int(ok.sum()))
    # bin 7: window 4..10, valid = bins 4 (0.5) and 10 (0.5) -> 1.0 < 3.0
    assert not ok[7]
    # bin 3: window 0..6 -> valid 0..4 (5 bins, weight 4.5) -> ok
    assert ok[3]


def test_window_at_vod_edges_counts_missing_outside_bins() -> None:
    n = 10
    score, ok = sc.window_scores(np.ones(n), np.ones(n, bool), n * BIN_MS)
    assert ok.all()  # bin 0: 1+1+1+0.5 = 3.5 >= 3
    score, ok = sc.window_scores(np.ones(2), np.ones(2, bool), 2 * BIN_MS)
    assert not ok.any()  # only 10 s of VOD: never half a 30 s window


def test_no_peak_in_a_bin_without_its_own_score() -> None:
    n = 20
    z = np.zeros(n)
    z[9], z[11] = 6.0, 6.0
    mask = np.ones(n, bool)
    mask[10] = False  # the window at bin 10 would average both bumps
    score, ok = sc.window_scores(z, mask, n * BIN_MS)
    assert not ok[10]
    assert 10 not in sc.local_maxima(score, ok, 1.0)


def test_short_last_bin_is_duration_weighted_in_window() -> None:
    d = 9 * BIN_MS + 1  # last bin 1 ms
    z = np.zeros(10)
    z[9] = 1000.0
    score, _ = sc.window_scores(z, np.ones(10, bool), d)
    assert score[9] < 1.0


def test_local_maxima_plateau_counted_once_at_middle() -> None:
    s = np.array([0, 2, 2, 2, 0, 1, 3, 3, 1, 5], dtype=float)
    assert sc.local_maxima(s, np.ones(10, bool), 1.0) == [2, 6, 9]


def test_local_maxima_rising_plateau_is_not_a_peak() -> None:
    s = np.array([0, 2, 2, 3, 0], dtype=float)
    assert sc.local_maxima(s, np.ones(5, bool), 1.0) == [3]


def test_local_maxima_masked_neighbours_count_as_lower() -> None:
    s = np.array([5, 9, 2], dtype=float)
    assert sc.local_maxima(s, np.array([True, False, True]), 1.0) == [0, 2]


def test_candidate_is_peak_pm_15s_clamped_to_vod() -> None:
    n = 200
    z = bump(n, 1, 8.0) + bump(n, 100, 8.0) + bump(n, 199, 8.0)
    d = n * BIN_MS - 2000  # last bin 3 s
    picks = sc.rank(mk(d, audio=z, chat=None))
    by_peak = {c.peak_ms: c for c in picks}
    # Near the start the window averages fewer (valid) bins, so the bump's
    # first bin scores highest: the peak is bin 0, centre 2.5 s.
    assert set(by_peak) == {2500, 502_500, 199 * BIN_MS + 1500}
    assert (by_peak[2500].start_ms, by_peak[2500].end_ms) == (0, 17_500)
    assert (by_peak[502_500].start_ms, by_peak[502_500].end_ms) == (487_500, 517_500)
    last = by_peak[199 * BIN_MS + 1500]
    assert (last.start_ms, last.end_ms) == (last.peak_ms - 15_000, d)


# ---------------------------------------------------------------- T27

def test_t27_all_peaks_below_threshold_gives_zero_candidates() -> None:
    n = 720
    z = np.zeros(n)
    for c in range(50, n - 50, 60):
        z += bump(n, c, 0.9, width=10)  # window scores stay below 1.0
    # Skip the group z-score so the threshold applies to these exact values.
    v, m, _ = sc.fuse(mk(n * BIN_MS, audio=z, chat=None))
    score, ok = sc.window_scores(v, m, n * BIN_MS)
    assert score[ok].max() < 1.0
    assert sc.local_maxima(score, ok, 1.0) == []


def test_t27_end_to_end_weak_peaks_give_zero_candidates() -> None:
    """Through rank(): the threshold applies after the group z-score. Weak
    bumps on a strongly alternating (30 s-averages-to-zero) background stay
    below 1.0 after re-normalization, so rank returns nothing."""
    n = 720
    z = np.where(np.arange(n) % 2 == 0, 3.0, -3.0)
    for c in range(50, n - 50, 60):
        z = z + bump(n, c, 1.0, width=2)
    s = mk(n * BIN_MS, audio=z, chat=z)
    assert sc.rank(s) == []


def test_t27_rank_with_high_threshold_returns_empty_not_padded() -> None:
    rng = np.random.default_rng(3)
    n = 720
    s = mk(n * BIN_MS, audio=rng.standard_normal(n), chat=rng.standard_normal(n))
    assert sc.rank(s, threshold=100.0) == []
    some = sc.rank(s, threshold=1.0)
    assert len(some) < 20  # noise only: fewer than the cap, never padded up


# ---------------------------------------------------------------- T28

def C(start: int, end: int, score: float, peak: int | None = None) -> Candidate:
    return Candidate(0, start, end, (start + end) // 2 if peak is None else peak, score)


def test_t28_iou() -> None:
    assert sc.iou((0, 30), (10, 40)) == pytest.approx(0.5)
    assert sc.iou((0, 30), (15, 45)) == pytest.approx(1 / 3)
    assert sc.iou((0, 30), (30, 60)) == 0.0


def test_t28_overlapping_suppressed_close_but_separate_kept() -> None:
    out = sc.deduplicate([
        C(0, 30_000, 5.0),
        C(10_000, 40_000, 4.0),   # IoU 0.5 with the first: dropped
        C(5_000, 35_000, 6.0),    # IoU 0.71 with first... but ranked first, so first is dropped
        C(36_000, 66_000, 3.0),   # 1 s gap: separate, kept
        C(50_000, 80_000, 2.0),   # IoU 16/44 < 0.5 with the previous: kept
    ])
    assert [(c.start_ms, c.score) for c in out] == [(5_000, 6.0), (36_000, 3.0), (50_000, 2.0)]
    assert [c.rank for c in out] == [1, 2, 3]


def test_t28_iou_exactly_half_is_suppressed() -> None:
    out = sc.deduplicate([C(0, 30_000, 5.0), C(10_000, 40_000, 4.0)])
    assert [c.start_ms for c in out] == [0]
    # Shift by 10 001 ms: overlap 19 999 / union 40 001, just under 0.5 -> kept.
    out = sc.deduplicate([C(0, 30_000, 5.0), C(10_001, 40_001, 4.0)])
    assert [c.start_ms for c in out] == [0, 10_001]


def test_t28_end_to_end_separate_peaks_kept() -> None:
    n = 400
    z = bump(n, 100, 8.0) + bump(n, 107, 6.0) + bump(n, 200, 7.0)  # 35 s apart: separate events
    picks = sc.rank(mk(n * BIN_MS, audio=z, chat=None))
    peaks = [c.peak_ms // BIN_MS for c in picks[:3]]
    assert peaks == [100, 200, 107]
    for i, a in enumerate(picks):
        for b in picks[i + 1:]:
            assert sc.iou((a.start_ms, a.end_ms), (b.start_ms, b.end_ms)) < 0.5


def test_dedup_keeps_at_most_limit() -> None:
    cands = [C(i * 40_000, i * 40_000 + 30_000, 1.0 + i) for i in range(30)]
    out = sc.deduplicate(cands)
    assert len(out) == 20 and out[0].score == 30.0


# ---------------------------------------------------------------- T29

def test_t29_tied_scores_earlier_first_every_run() -> None:
    n = 720
    z = sum(bump(n, c, 6.0) for c in (600, 100, 350))
    s = mk(n * BIN_MS, audio=z, chat=z)
    first = sc.rank(s)
    assert [c.peak_ms // BIN_MS for c in first[:3]] == [100, 350, 600]
    assert first[0].score == first[1].score == first[2].score
    for _ in range(5):
        assert sc.rank(s) == first


def test_t29_dedup_tie_break_is_order_independent() -> None:
    cands = [C(i * 100_000, i * 100_000 + 30_000, 2.0) for i in range(5)]
    a = sc.deduplicate(cands)
    b = sc.deduplicate(list(reversed(cands)))
    assert a == b and [c.start_ms for c in a] == sorted(c.start_ms for c in a)


# ------------------------------------------------------------- properties

@settings(max_examples=60, deadline=None)
@given(
    n=st.integers(1, 400),
    last=st.integers(1, BIN_MS),
    seed=st.integers(0, 2**32 - 1),
    p_mask=st.floats(0, 1),
    wa=st.sampled_from([0.0, 0.5, 1.0, 2.0]),
    wc=st.sampled_from([0.0, 0.5, 1.0, 2.0]),
)
def test_rank_invariants(n, last, seed, p_mask, wa, wc) -> None:
    d = (n - 1) * BIN_MS + last
    rng = np.random.default_rng(seed)
    s = mk(d, audio=rng.standard_normal(n) * 2, chat=rng.standard_normal(n) * 2,
           audio_mask=rng.random(n) >= p_mask, chat_mask=rng.random(n) >= p_mask)
    picks = sc.rank(s, {"audio": wa, "chat": wc})
    assert picks == sc.rank(s, {"audio": wa, "chat": wc})
    assert len(picks) <= 20
    assert [c.rank for c in picks] == list(range(1, len(picks) + 1))
    keys = [(-c.score, c.peak_ms) for c in picks]
    assert keys == sorted(keys)
    for i, c in enumerate(picks):
        assert 0 <= c.start_ms < c.end_ms <= d and c.start_ms <= c.peak_ms <= c.end_ms
        assert c.end_ms - c.start_ms <= 30_000
        assert c.score >= 1.0 and math.isfinite(c.score)
        for b in picks[i + 1:]:
            assert sc.iou((c.start_ms, c.end_ms), (b.start_ms, b.end_ms)) < 0.5
    if wa == 0 and wc == 0:
        assert picks == []


def test_rank_from_real_compute_signals_pipeline() -> None:
    d = 2 * H
    n = sig.bin_count(d)
    rng = np.random.default_rng(7)
    db = -30 + rng.standard_normal(n)
    db[700:703] += 25  # a loud moment at ~58 min
    chat = sorted(int(t) for t in rng.uniform(0, d, 20_000))
    chat += [703 * BIN_MS + i * 10 for i in range(300)]  # chat reacts 15 s later
    s = sig.compute_signals(d, audio_db=db, chat_times_ms=sorted(chat))
    picks = sc.rank(s)
    assert picks and abs(picks[0].peak_ms - 701 * BIN_MS) <= 2 * BIN_MS
    assert picks[0].to_json()["id"] == picks[0].id


def test_rank_rejects_bad_args() -> None:
    s = mk(60_000, audio=np.zeros(12), chat=None)
    with pytest.raises(ValueError):
        sc.rank(s, threshold=float("nan"))
    with pytest.raises(ValueError):
        sc.rank(s, max_candidates=21)
