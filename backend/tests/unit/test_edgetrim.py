"""Edge silence trim, pure rule (W4-T1, test T38: never cuts speech; at most 1 s per edge)."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.edgetrim import (
    FRAME_MS, GUARD_MS, MAX_TRIM_MS, MIN_LEN_MS, MIN_TRIM_MS, SAMPLE_RATE, SILENCE_DBFS, SPAN_MS, enabled,
    frame_levels, plan_trim, threshold_dbfs,
)

N = SPAN_MS // FRAME_MS  # 60 frames per edge
Q, LOUD = -90.0, -20.0
A, B = 100_000, 130_000  # a 30 s clip
COVER = [(A - 60_000, B + 60_000)]  # one ASR window around the whole clip


def plan(start, end, head, tail, words, *, transcribed=COVER, **kw):
    return plan_trim(start, end, head, tail, words, transcribed=transcribed, **kw)


@dataclass(frozen=True)
class W:
    start_ms: int
    end_ms: int


def quiet(n: int = N) -> list[float]:
    return [Q] * n


def head_sound_at(ms: int) -> list[float]:
    """Silent until ``ms`` after the clip start, sound after."""
    k = ms // FRAME_MS
    return [Q] * k + [LOUD] * (N - k)


def tail_sound_until(ms_before_end: int) -> list[float]:
    """Sound until ``ms_before_end`` before the clip end, silent after."""
    k = ms_before_end // FRAME_MS
    return [LOUD] * (N - k) + [Q] * k


def test_t38_long_silence_is_trimmed_by_at_most_one_second_per_edge():
    t = plan(A, B, quiet(), quiet(), [])
    assert (t.head_ms, t.tail_ms) == (MAX_TRIM_MS, MAX_TRIM_MS) == (1000, 1000)
    assert (t.start_ms, t.end_ms, t.code) == (A + 1000, B - 1000, "trimmed")


def test_sound_after_half_a_second_keeps_a_guard_before_it():
    t = plan(A, B, head_sound_at(500), tail_sound_until(700), [])
    assert (t.head_ms, t.tail_ms) == (500 - GUARD_MS, 700 - GUARD_MS) == (300, 500)


def test_t38_words_in_silent_audio_are_never_cut():
    """Quiet speech below the threshold: the transcript still protects it."""
    words = [W(A + 400, A + 700), W(B - 900, B - 600)]
    t = plan(A, B, quiet(), quiet(), words)
    assert t.head_ms == 400 - GUARD_MS and t.tail_ms == 600 - GUARD_MS
    for w in words:
        assert t.start_ms <= w.start_ms - GUARD_MS and w.end_ms + GUARD_MS <= t.end_ms


def test_t38_a_word_crossing_an_edge_stops_the_trim():
    t = plan(A, B, quiet(), quiet(), [W(A - 100, A + 200), W(B - 50, B + 300)])
    assert (t.head_ms, t.tail_ms, t.code) == (0, 0, "none")
    assert (t.start_ms, t.end_ms) == (A, B)


def test_t38_an_edge_without_a_transcript_is_not_trimmed():
    """ASR failed or never ran there: quiet speech under the threshold could be cut, so keep it."""
    none = plan(A, B, quiet(), quiet(), [], transcribed=[])
    assert (none.head_ms, none.tail_ms, none.code) == (0, 0, "none")
    # The window ends 400 ms into the clip; the next one starts 500 ms before the end.
    part = plan(A, B, quiet(), quiet(), [], transcribed=[(A - 60_000, A + 400), (B - 500, B + 60_000)])
    assert (part.head_ms, part.tail_ms) == (400, 500)
    # A window that ends exactly at the clip start does not cover it.
    assert plan(A, B, quiet(), quiet(), [], transcribed=[(A - 60_000, A), (B, B + 1)]).code == "none"


def test_words_outside_the_clip_do_not_matter():
    t = plan(A, B, quiet(), quiet(), [W(A - 900, A - 10), W(B + 10, B + 500)])
    assert (t.head_ms, t.tail_ms) == (1000, 1000)


def test_t38_a_loud_moment_inside_the_silence_is_not_cut():
    head = quiet()
    head[30] = LOUD  # 600-620 ms: a short bang
    tail = quiet()
    tail[-10] = LOUD  # 200-180 ms before the end
    t = plan(A, B, head, tail, [])
    assert t.head_ms == 600 - GUARD_MS
    assert t.tail_ms == 0  # 180 ms of silence after it: under the guard


def test_frames_that_could_not_be_read_count_as_sound():
    for bad in (math.inf, math.nan):
        head = quiet()
        head[10] = bad
        assert plan(A, B, head, quiet(), []).head_ms == 0  # 200 ms - guard = 0
    assert plan(A, B, quiet(20), quiet(), []).head_ms == 20 * FRAME_MS - GUARD_MS  # short read


def test_trims_under_100_ms_are_dropped():
    t = plan(A, B, head_sound_at(280), tail_sound_until(300), [])
    assert t.head_ms == 0 and t.tail_ms == MIN_TRIM_MS


def test_clips_under_ten_seconds_are_not_trimmed_and_none_is_trimmed_below_it():
    short = plan(A, A + MIN_LEN_MS - 1, quiet(), quiet(), [])
    assert (short.head_ms, short.tail_ms, short.code) == (0, 0, "none")
    near = plan(A, A + MIN_LEN_MS + 1_500, quiet(), quiet(), [])
    assert (near.head_ms, near.tail_ms) == (1000, 500)
    assert near.end_ms - near.start_ms == MIN_LEN_MS


def test_threshold_is_configurable():
    t = plan(A, B, [-45.0] * N, [-45.0] * N, [])
    assert t.head_ms == 0
    t = plan(A, B, [-45.0] * N, [-45.0] * N, [], threshold=-40.0)
    assert t.head_ms == 1000


def test_env_settings():
    assert threshold_dbfs({}) == SILENCE_DBFS == -50.0
    assert threshold_dbfs({"CLIPSTUDIO_TRIM_SILENCE_DB": "-42.5"}) == -42.5
    for bad in ("x", "nan", "-5", "-200", "inf"):
        assert threshold_dbfs({"CLIPSTUDIO_TRIM_SILENCE_DB": bad}) == SILENCE_DBFS
    assert enabled({}) and enabled({"CLIPSTUDIO_EDGE_TRIM": "1"})
    assert not enabled({"CLIPSTUDIO_EDGE_TRIM": "0"}) and not enabled({"CLIPSTUDIO_EDGE_TRIM": "off"})


def test_frame_levels():
    n = SAMPLE_RATE * FRAME_MS // 1000
    t = np.arange(3 * n) / SAMPLE_RATE
    sine = (np.sin(2 * np.pi * 1000 * t) * 32767).astype("<i2")
    digital_zero = np.zeros(n, dtype="<i2")
    levels = frame_levels(np.concatenate([sine[:n], digital_zero, sine[: n // 2]]), 4)
    assert levels[0] == pytest.approx(-3.0, abs=0.1)
    assert levels[1] == -math.inf
    assert levels[2] == math.inf and levels[3] == math.inf  # half a frame, then nothing


@settings(max_examples=400, deadline=None)
@given(
    head=st.lists(st.sampled_from([Q, -55.0, -50.0, -49.9, LOUD, math.inf]), min_size=0, max_size=N),
    tail=st.lists(st.sampled_from([Q, -55.0, -50.0, -49.9, LOUD, math.inf]), min_size=0, max_size=N),
    length=st.integers(1_000, 90_000),
    raw_words=st.lists(st.tuples(st.integers(-3_000, 93_000), st.integers(0, 2_000)), max_size=6),
    cuts=st.lists(st.integers(-2_000, 92_000), max_size=4, unique=True),
)
def test_t38_property_never_cuts_speech_or_sound_and_at_most_one_second(head, tail, length, raw_words, cuts):
    start, end = A, A + length
    words = [W(A + s, A + s + d) for s, d in raw_words]
    # Transcribed windows: the span around the clip, split at the cut points with every other piece failed.
    edges = sorted({A - 60_000, *(A + c for c in cuts), A + 150_000})
    windows = [(a, b) for i, (a, b) in enumerate(zip(edges, edges[1:])) if i % 2 == 0]
    t = plan(start, end, head, tail, words, transcribed=windows)
    for a, b, cut in ((start, start + t.head_ms, t.head_ms), (end - t.tail_ms, end, t.tail_ms)):
        if cut:  # every cut part lies inside one transcribed window
            assert any(wa <= a and b <= wb for wa, wb in windows)
    assert 0 <= t.head_ms <= MAX_TRIM_MS and 0 <= t.tail_ms <= MAX_TRIM_MS
    assert t.head_ms in (0,) or t.head_ms >= MIN_TRIM_MS
    assert t.tail_ms in (0,) or t.tail_ms >= MIN_TRIM_MS
    assert (t.start_ms, t.end_ms) == (start + t.head_ms, end - t.tail_ms)
    if t.head_ms or t.tail_ms:
        assert t.end_ms - t.start_ms >= MIN_LEN_MS
    # The cut part plus the guard is all silent frames, read in full.
    for levels, cut in ((head, t.head_ms), (list(reversed(tail)), t.tail_ms)):
        if cut:
            k = (cut + GUARD_MS) // FRAME_MS
            assert len(levels) >= k and all(x <= SILENCE_DBFS for x in levels[:k])
    # No word that touches the clip is within the guard of a cut part.
    for w in words:
        if w.end_ms > start and w.start_ms < end:
            assert w.start_ms - GUARD_MS >= t.start_ms or t.head_ms == 0
            assert w.end_ms + GUARD_MS <= t.end_ms or t.tail_ms == 0
