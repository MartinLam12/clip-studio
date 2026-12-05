"""W3-S1: signal bins, masking, normalization and chat lag (docs/SPEC.md "Moment scoring").

T24 (signals half): constant signals are inactive, no division by zero.
The "all weights 0 -> no candidates" half needs fusion and ranking (W3-S2).
T26: a 15 s chat lag shifts exactly 3 bins and masks the tail.
"""

from __future__ import annotations

import math
import struct
import warnings
import wave

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.analysis import signals as sig
from app.analysis.signals import BIN_MS, Series


# ---------------------------------------------------------------- binning

@pytest.mark.parametrize(
    ("duration_ms", "n", "last_weight"),
    [(5000, 1, 1.0), (5001, 2, 0.0002), (12_500, 3, 0.5), (60_000, 12, 1.0), (1, 1, 0.0002)],
)
def test_bin_count_and_last_weight(duration_ms: int, n: int, last_weight: float) -> None:
    w = sig.bin_weights(duration_ms)
    assert len(w) == n == sig.bin_count(duration_ms)
    assert w[:-1].tolist() == [1.0] * (n - 1)
    assert w[-1] == pytest.approx(last_weight)


@pytest.mark.parametrize("bad", [0, -5, 1.5, True, None])
def test_bin_count_rejects_bad_duration(bad: object) -> None:
    with pytest.raises(ValueError):
        sig.bin_count(bad)  # type: ignore[arg-type]


def test_chat_rate_is_duration_weighted_in_last_bin() -> None:
    # 12.5 s: bins [0,5) [5,10) [10,12.5). 2 messages in the half bin = 4 per full bin.
    times = [0, 4999, 5000, 10_000, 12_500]  # 12 500 == duration: counted in the last bin
    rate, mask = sig.chat_rate(times, 12_500)
    assert rate.tolist() == [2.0, 1.0, 4.0]
    assert mask.all()


def test_chat_rate_ignores_out_of_range_messages() -> None:
    rate, _ = sig.chat_rate([-1, 0, 12_501, 99_999], 12_500)
    assert rate.tolist() == [1.0, 0.0, 0.0]


def test_trailing_baseline_uses_only_earlier_valid_bins() -> None:
    values = np.array([1.0, 3.0, 100.0, 5.0, 7.0])
    mask = np.array([True, True, False, True, True])
    out, out_mask = sig.against_trailing_baseline(values, mask, window_bins=2)
    # bin 0: no history -> masked; bin 1: 3-1; bin 2 stays masked;
    # The window is time (bins [i-2, i)), not "last 2 valid bins".
    # bin 3: 5 - mean(3) (masked bin 2 is skipped, not zero); bin 4: 7 - mean(5)
    assert out_mask.tolist() == [False, True, False, True, True]
    assert out[1] == pytest.approx(2.0)
    assert out[3] == pytest.approx(2.0)
    assert out[4] == pytest.approx(2.0)


def test_chat_signal_baseline_is_ten_minutes() -> None:
    assert sig.CHAT_BASELINE_MS == 600_000
    # Steady 1 msg/bin for 20 min, then a burst: the burst stands out.
    times = [i * BIN_MS for i in range(240)] + [240 * BIN_MS + k for k in range(50)]
    s = sig.chat_signal(times, 245 * BIN_MS)
    assert not s.mask[0]  # no history yet
    assert s.values[240] == pytest.approx(49.0)
    assert s.values[100] == pytest.approx(0.0)


# ------------------------------------------------------------- normalize

def test_zscore_over_valid_bins_only() -> None:
    values = np.array([1.0, 2.0, 3.0, 1e9])
    mask = np.array([True, True, True, False])
    z = sig.normalize(Series("audio", values, mask))
    assert z.active
    assert z.mask.tolist() == [True, True, True, False]
    assert z.values[:3] == pytest.approx([-1.2247449, 0.0, 1.2247449])
    assert z.values[3] == 0.0 or math.isnan(z.values[3])  # masked: value is ignored


def test_zscore_clipped_to_five() -> None:
    values = np.zeros(1000)
    values[0] = 1000.0
    z = sig.normalize(Series("chat", values, np.ones(1000, bool)))
    assert z.values.max() == 5.0
    assert z.values.min() >= -5.0


# T24 (signals half)
@pytest.mark.parametrize("const", [0.0, 3.0, -70.0])
def test_t24_constant_series_is_inactive_without_division(const: float) -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # numpy divide-by-zero would raise
        z = sig.normalize(Series("audio", np.full(50, const), np.ones(50, bool)))
    assert not z.active
    assert not z.mask.any()
    assert np.isfinite(z.values).all()


def test_t24_near_constant_and_empty_are_inactive() -> None:
    near = np.full(50, 1.0)
    near[3] += 1e-12
    assert not sig.normalize(Series("audio", near, np.ones(50, bool))).active
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert not sig.normalize(Series("audio", np.zeros(5), np.zeros(5, bool))).active
        assert not sig.normalize(Series("audio", np.zeros(5), np.array([1, 0, 0, 0, 0], bool))).active


def test_t24_constant_chat_end_to_end() -> None:
    # One message every bin: after the baseline, chat change is 0 everywhere.
    times = [i * BIN_MS for i in range(100)]
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        s = sig.compute_signals(100 * BIN_MS, audio_db=np.full(100, -20.0), chat_times_ms=times)
    assert not s.audio.active and not s.chat.active
    assert not s.audio.mask.any() and not s.chat.mask.any()


@given(st.lists(st.floats(-1e6, 1e6, allow_nan=False), min_size=1, max_size=200))
def test_normalize_never_produces_nonfinite(xs: list[float]) -> None:
    v = np.array(xs)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        z = sig.normalize(Series("audio", v, np.ones(len(v), bool)))
    assert np.isfinite(z.values).all()
    if z.active:
        assert np.abs(z.values[z.mask]).max() <= 5.0


# ----------------------------------------------------------------- chat lag

def test_t26_fifteen_second_lag_shifts_three_bins_and_masks_tail() -> None:
    values = np.arange(10, dtype=float)
    mask = np.ones(10, bool)
    mask[6] = False
    out = sig.shift_back(Series("chat", values, mask, active=True), 15_000)
    assert sig.lag_bins(15_000) == 3
    assert out.mask.tolist() == [True, True, True, False, True, True, True, False, False, False]
    assert out.values[out.mask].tolist() == [3.0, 4.0, 5.0, 7.0, 8.0, 9.0]
    assert out.active


def test_t26_default_lag_in_compute_signals() -> None:
    assert sig.DEFAULT_CHAT_LAG_MS == 15_000
    n = 300
    times = [i * BIN_MS for i in range(n)] + [200 * BIN_MS + k for k in range(40)]
    s = sig.compute_signals(n * BIN_MS, audio_db=None, chat_times_ms=times)
    # Burst in bin 200 is attributed to the moment 15 s earlier.
    assert int(np.argmax(np.where(s.chat.mask, s.chat.values, -np.inf))) == 197
    assert s.chat.mask[-3:].tolist() == [False, False, False]


def test_zero_lag_is_identity() -> None:
    v = Series("chat", np.arange(4.0), np.ones(4, bool), active=True)
    out = sig.shift_back(v, 0)
    assert out.values.tolist() == v.values.tolist() and out.mask.tolist() == v.mask.tolist()


@pytest.mark.parametrize("bad", [-5000, 35_000, 7_000, 2_500, 15_000.0, True])
def test_lag_must_be_0_to_30s_in_5s_steps(bad: object) -> None:
    with pytest.raises(ValueError):
        sig.lag_bins(bad)  # type: ignore[arg-type]


def test_lag_longer_than_vod_masks_everything() -> None:
    out = sig.shift_back(Series("chat", np.arange(2.0), np.ones(2, bool), active=True), 30_000)
    assert not out.mask.any()
    assert not out.active


def test_short_last_bin_does_not_swamp_chat() -> None:
    # Review finding: a 1 ms last bin scaled one message to 5000/bin and
    # flattened every real burst. Such a bin is now masked for chat.
    rng = np.random.default_rng(7)
    n = 2880  # 4 h
    times = sorted(rng.integers(0, n * BIN_MS, 20_000).tolist()) + [1000 * BIN_MS + k for k in range(60)]
    for duration in (n * BIN_MS, n * BIN_MS + 1):
        s = sig.compute_signals(duration, audio_db=None, chat_times_ms=times + [duration], chat_lag_ms=0)
        assert s.chat.values[1000] == 5.0
    rate, mask = sig.chat_rate([n * BIN_MS + 1], n * BIN_MS + 1)
    assert not mask[-1] and mask[:-1].all()
    rate, mask = sig.chat_rate([12_500], 12_500)  # half bin: still valid, weighted
    assert mask.all() and rate[-1] == 2.0


# --------------------------------------------------------- availability

def test_missing_chat_is_masked_not_zero() -> None:
    s = sig.compute_signals(60_000, audio_db=np.linspace(-30, -10, 12), chat_times_ms=None)
    assert s.chat.available is False
    assert not s.chat.mask.any()
    assert s.audio.available and s.audio.mask.any()
    doc = s.to_json()
    assert doc["chat"]["z"] == [None] * 12
    assert doc["chat"]["available"] is False


def test_empty_chat_list_is_available_but_inactive() -> None:
    s = sig.compute_signals(60_000, audio_db=None, chat_times_ms=[])
    assert s.chat.available and not s.chat.active
    assert s.audio.available is False


def test_audio_length_must_match_bins() -> None:
    with pytest.raises(ValueError):
        sig.compute_signals(60_000, audio_db=np.zeros(11), chat_times_ms=None)


def test_audio_nan_bins_are_masked() -> None:
    db = np.linspace(-40, -10, 12)
    db[5] = np.nan  # audio missing for this bin
    s = sig.compute_signals(60_000, audio_db=db, chat_times_ms=None)
    assert not s.audio.mask[5]


def test_to_json_round_trip_and_masked_are_null() -> None:
    db = np.array([-30.0, -20, -25, -10, -40, -30, -22, -18, -35, -20, -15, -28])
    times = [0, 6000, 6001, 30_000, 30_001, 30_002, 59_000]
    s = sig.compute_signals(60_000, audio_db=db, chat_times_ms=times, chat_lag_ms=5000)
    doc = s.to_json()
    assert doc["schema_version"] == sig.SIGNALS_SCHEMA_VERSION
    assert doc["bin_ms"] == 5000 and doc["n_bins"] == 12 and doc["chat_lag_ms"] == 5000
    for name in ("audio", "chat"):
        series = getattr(s, name)
        assert doc[name]["z"] == [round(float(v), 6) if m else None for v, m in zip(series.values, series.mask)]
    back = sig.Signals.from_json(doc)
    assert back.to_json() == doc


def test_deterministic() -> None:
    db = np.random.default_rng(1).normal(-25, 5, 200)
    times = sorted(np.random.default_rng(2).integers(0, 1_000_000, 2000).tolist())
    a = sig.compute_signals(1_000_000, audio_db=db, chat_times_ms=times).to_json()
    b = sig.compute_signals(1_000_000, audio_db=db.copy(), chat_times_ms=list(times)).to_json()
    assert a == b


# ---------------------------------------------------------- audio loudness

def _write_wav(path, samples: np.ndarray, rate: int = 16_000) -> None:
    pcm = np.clip(samples * 32767, -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())


def test_loudness_bins_from_wav(tmp_path) -> None:
    rate = 16_000
    t = np.arange(int(12.5 * rate)) / rate
    amp = np.where(t < 5, 0.01, np.where(t < 10, 0.5, 0.0))  # quiet, loud, digital silence (half bin)
    _write_wav(tmp_path / "a.wav", amp * np.sin(2 * np.pi * 440 * t))
    db = sig.loudness_bins(tmp_path / "a.wav", 12_500)
    assert len(db) == 3
    # Sine RMS = amp / sqrt(2)
    assert db[0] == pytest.approx(20 * math.log10(0.01 / math.sqrt(2)), abs=0.1)
    assert db[1] == pytest.approx(20 * math.log10(0.5 / math.sqrt(2)), abs=0.1)
    assert db[2] == sig.SILENCE_FLOOR_DB


def test_loudness_bins_short_file_masks_missing_tail(tmp_path) -> None:
    rate = 16_000
    _write_wav(tmp_path / "a.wav", np.full(7 * rate, 0.1))
    db = sig.loudness_bins(tmp_path / "a.wav", 20_000)
    assert len(db) == 4
    assert np.isfinite(db[0])
    assert np.isnan(db[1:]).all()  # [5,10) is only 40% covered; nothing after 7 s


def test_loudness_bins_rejects_wrong_format(tmp_path) -> None:
    with wave.open(str(tmp_path / "s.wav"), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(16_000)
        w.writeframes(struct.pack("<hh", 0, 0) * 100)
    with pytest.raises(sig.SignalsError):
        sig.loudness_bins(tmp_path / "s.wav", 1000)
