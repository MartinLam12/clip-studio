"""ASR interface and fake adapter (W2-A1). No real ASR runs in CI (docs/SPEC.md "Test plan")."""

import math
import threading
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from app.analysis.asr import (
    AsrBackend,
    AsrError,
    AsrResult,
    AsrWord,
    FakeAsr,
    RawWord,
    drop_window_tail,
    normalize_words,
)
from app.proc import Cancelled

WAV = Path("/nonexistent/window.wav")


def w(text: str, start: int, end: int, prob: float | None = None) -> AsrWord:
    return AsrWord(text=text, start_ms=start, end_ms=end, prob=prob)


# AsrWord / AsrResult validation --------------------------------------------


@pytest.mark.parametrize(
    "kwargs",
    [
        {"text": "hi", "start_ms": -1, "end_ms": 10},
        {"text": "hi", "start_ms": 20, "end_ms": 10},
        {"text": "   ", "start_ms": 0, "end_ms": 10},
        {"text": "", "start_ms": 0, "end_ms": 10},
        {"text": "hi", "start_ms": 0, "end_ms": 10, "prob": 1.5},
        {"text": "hi", "start_ms": 0, "end_ms": 10, "prob": float("nan")},
    ],
)
def test_word_rejects_bad_values(kwargs):
    with pytest.raises(ValidationError):
        AsrWord(**kwargs)


def test_word_text_is_stripped_and_frozen():
    word = w("  hello ", 0, 100)
    assert word.text == "hello"
    with pytest.raises(ValidationError):
        word.text = "x"  # type: ignore[misc]


def test_result_rejects_unsorted_or_overlapping_words():
    with pytest.raises(ValidationError):
        AsrResult(words=(w("b", 100, 200), w("a", 0, 50)), backend="x", model="m")
    with pytest.raises(ValidationError):
        AsrResult(words=(w("a", 0, 150), w("b", 100, 200)), backend="x", model="m")


def test_result_cache_identity_names_backend_model_and_version():
    res = AsrResult(words=(), backend="fake", model="m1", backend_version="3")
    assert res.cache_identity() == {"backend": "fake", "model": "m1", "backend_version": "3", "language": None}


# normalize_words: what every real adapter passes its raw output through ----


def test_normalize_drops_empty_and_clamps_to_duration():
    raw = [
        RawWord(" hello", 0.0, 0.5, 0.9),
        RawWord("  ", 0.5, 0.6, 0.9),  # empty text: dropped
        RawWord("world", 0.6, 1.4, None),  # runs past the 1.2 s file: clamped
        RawWord("ghost", 1.5, 1.9, 0.5),  # starts after the end: dropped
    ]
    out = normalize_words(raw, duration_ms=1200)
    assert [(x.text, x.start_ms, x.end_ms) for x in out] == [("hello", 0, 500), ("world", 600, 1200)]


def test_normalize_fixes_inverted_and_overlapping_times():
    raw = [RawWord("a", 1.0, 0.8, None), RawWord("b", 0.9, 1.5, None), RawWord("c", 1.2, 1.3, None)]
    out = normalize_words(raw, duration_ms=10_000)
    # inverted word becomes zero-length; later words start no earlier than the previous end.
    assert [(x.text, x.start_ms, x.end_ms) for x in out] == [("a", 1000, 1000), ("b", 1000, 1500), ("c", 1500, 1500)]


def test_normalize_drops_non_finite_times_and_bad_probs():
    raw = [RawWord("a", float("nan"), 1.0, 0.5), RawWord("b", 0.0, 0.2, 7.0), RawWord("c", 0.3, float("inf"), 0.2)]
    out = normalize_words(raw, duration_ms=5000)
    assert [(x.text, x.prob) for x in out] == [("b", None)]


def test_normalize_handles_shapes_seen_in_the_benchmark():
    # Taken from W2-A1 runs on a 120 s window cut mid-word: whisper.cpp emits an
    # empty token; whisper DTW backends pile hallucinated words at the file end.
    raw = [
        RawWord(" world.", 114.9, 115.5, 0.9),
        RawWord("", 115.6, 115.6, None),
        RawWord(" minutes.", 119.2, 119.6, 0.8),
        RawWord(" I", 119.6, 119.6, 0.1),
        RawWord(" have", 119.6, 119.62, 0.1),
        RawWord(" a", 119.6, 119.6, 0.1),
        RawWord(" you.", 120.0, 120.04, 0.1),  # starts exactly at the end: dropped
    ]
    out = normalize_words(raw, duration_ms=120_000)
    assert [x.text for x in out] == ["world.", "minutes.", "I", "have", "a"]
    assert [x.start_ms for x in out] == [114_900, 119_200, 119_600, 119_600, 119_620]
    AsrResult(words=tuple(out), backend="x", model="m")


@given(
    st.lists(
        st.tuples(
            st.text(min_size=0, max_size=6),
            st.one_of(st.floats(min_value=-5, max_value=200), st.floats(), st.sampled_from([math.nan, math.inf])),
            st.one_of(st.floats(min_value=-5, max_value=200), st.floats(), st.sampled_from([math.nan, -math.inf])),
            st.one_of(st.none(), st.floats(allow_nan=True)),
        ),
        max_size=30,
    ),
    st.integers(min_value=0, max_value=120_000),
)
def test_normalize_always_yields_a_valid_result(raw, duration_ms):
    words = normalize_words([RawWord(*r) for r in raw], duration_ms=duration_ms)
    AsrResult(words=tuple(words), backend="x", model="m")  # validates order and overlap
    for x in words:
        assert 0 <= x.start_ms < duration_ms
        assert x.start_ms <= x.end_ms <= duration_ms
        assert x.text


# FakeAsr ---------------------------------------------------------------------


def test_fake_satisfies_protocol_and_returns_scripted_words():
    words = [w("hello", 0, 400), w("chat", 450, 900)]
    fake = FakeAsr(words)
    assert isinstance(fake, AsrBackend)
    res = fake.transcribe(WAV, duration_ms=2000, language="en")
    assert res.words == tuple(words)
    assert (res.backend, res.model, res.language) == ("fake", "fake-1", "en")
    assert fake.calls == [(WAV, 2000, "en")]


def test_fake_empty_script_means_confirmed_silence_not_failure():
    res = FakeAsr([]).transcribe(WAV, duration_ms=1000)
    assert res.words == ()


def test_fake_failure_raises_asr_error():
    fake = FakeAsr(fail="model crashed")
    with pytest.raises(AsrError, match="model crashed"):
        fake.transcribe(WAV, duration_ms=1000)
    assert len(fake.calls) == 1


def test_fake_callable_script_and_duration_clamp():
    def script(path: Path, duration_ms: int) -> list[RawWord]:
        return [RawWord("long", 0.0, 99.0, None)]

    res = FakeAsr(script).transcribe(WAV, duration_ms=1500)
    assert [(x.start_ms, x.end_ms) for x in res.words] == [(0, 1500)]


def test_fake_fixed_script_is_held_to_the_window_too():
    res = FakeAsr([w("a", 0, 5000), w("b", 6000, 7000)]).transcribe(WAV, duration_ms=1000)
    assert [(x.text, x.start_ms, x.end_ms) for x in res.words] == [("a", 0, 1000)]


def test_normalize_huge_finite_times_do_not_crash():
    out = normalize_words([RawWord("a", 0.1, 1e307), RawWord("b", 1e306, 1e307)], duration_ms=1000)
    assert [(x.text, x.start_ms, x.end_ms) for x in out] == [("a", 100, 1000)]


def test_normalize_drops_a_word_pushed_to_the_file_end():
    out = normalize_words([RawWord("a", 0.0, 1.0), RawWord("b", 0.5, 0.9)], duration_ms=1000)
    assert [x.text for x in out] == ["a"]


def test_fake_honours_cancel():
    ev = threading.Event()
    ev.set()
    with pytest.raises(Cancelled):
        FakeAsr([w("a", 0, 10)]).transcribe(WAV, duration_ms=100, cancel=ev)


# --- window-tail rule (W2-A2) ---------------------------------------------------


def _res(*spans: tuple[int, int]) -> AsrResult:
    return AsrResult(words=tuple(AsrWord(text=f"w{i}", start_ms=a, end_ms=b) for i, (a, b) in enumerate(spans)),
                     backend="fake", model="fake-1")


def test_tail_words_are_dropped_inside_the_vod():
    r = drop_window_tail(_res((0, 100), (9_000, 9_400), (9_499, 9_700), (9_700, 9_800), (9_900, 10_000)),
                         window_ms=10_000, at_vod_end=False)
    # A start at 9 499 ms is kept even though it runs into the tail; later starts are gone.
    assert [(w.start_ms, w.end_ms) for w in r.words] == [(0, 100), (9_000, 9_400), (9_499, 9_700)]


def test_tail_words_are_kept_at_the_vod_end():
    src = _res((0, 100), (9_600, 9_900))
    assert drop_window_tail(src, window_ms=10_000, at_vod_end=True) == src


def test_window_shorter_than_the_tail_keeps_nothing_inside_the_vod():
    assert drop_window_tail(_res((0, 100)), window_ms=400, at_vod_end=False).words == ()


def test_tail_rule_keeps_backend_identity_and_empty_result():
    r = drop_window_tail(_res(), window_ms=10_000, at_vod_end=False)
    assert r.words == () and r.backend == "fake" and r.model == "fake-1"
