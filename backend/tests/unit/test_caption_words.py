"""W2-C1: transcript words (VOD time) -> ClipSpec caption words, and the T19 warnings."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.analysis.asr import AsrError, AsrWord, FakeAsr, RawWord, normalize_words
from app.caption_words import (
    ASR_FAILED,
    ASR_PARTIAL,
    NO_SPEECH,
    Transcript,
    VodWord,
    Window,
    build_caption_words,
)
from app.captions import compile_ass, word_frames
from app.fonts import FontInfo
from app.schemas import Segment
from tests.specs import make_spec

WAV = Path("window.wav")
FONT = FontInfo(family="Arial", weight=700)


def seg(i: int, a: int, b: int) -> Segment:
    return Segment(id=f"seg_{i:02d}", source_in_ms=a, source_out_ms=b)


def w(text, a, b, joins=False):
    return AsrWord(text=text, start_ms=a, end_ms=b, joins_previous=joins)


def transcribe(windows: list[tuple[int, int]], asr: FakeAsr) -> Transcript:
    """What W2-A2 will do: one ASR call per window, failures recorded, not raised."""
    done, failed = [], []
    for a, b in windows:
        try:
            done.append((a, b, asr.transcribe(WAV, duration_ms=b - a)))
        except AsrError as e:
            failed.append((a, b, str(e)))
    return Transcript.from_windows(done, failed=failed)


def as_tuples(words):
    return [(x.segment_id, x.start_offset_ms, x.end_offset_ms, x.text) for x in words]


# --- mapping to segment offsets ------------------------------------------------------


def test_window_words_are_moved_to_vod_time():
    t = transcribe([(10_000, 20_000)], FakeAsr([w("hi", 500, 900)]))
    assert t.words == (VodWord(text="hi", start_ms=10_500, end_ms=10_900),)
    assert t.windows == (Window(start_ms=10_000, end_ms=20_000),)


def test_words_rebased_per_segment_cut_words_dropped_straddlers_clipped():
    t = Transcript(
        windows=[Window(start_ms=0, end_ms=20_000)],
        words=[
            VodWord(text="before", start_ms=500, end_ms=900),  # before the clip
            VodWord(text="edge", start_ms=900, end_ms=1_300),  # straddles the clip start
            VodWord(text="one", start_ms=1_300, end_ms=1_700),
            VodWord(text="across", start_ms=2_800, end_ms=3_400),  # straddles the cut
            VodWord(text="gap", start_ms=4_000, end_ms=4_500),  # inside the cut: gone
            VodWord(text="two", start_ms=5_100, end_ms=5_400),
            VodWord(text="late", start_ms=5_900, end_ms=7_000),  # straddles the clip end
            VodWord(text="after", start_ms=7_000, end_ms=7_500),
        ],
    )
    out = build_caption_words([seg(0, 1_000, 3_000), seg(1, 5_000, 6_000)], t)
    assert as_tuples(out.words) == [
        ("seg_00", 0, 300, "edge"),
        ("seg_00", 300, 700, "one"),
        ("seg_00", 1_800, 2_000, "across"),
        ("seg_01", 100, 400, "two"),
        ("seg_01", 900, 1_000, "late"),
    ]
    assert out.warnings == ()


def test_segment_order_is_output_order_not_source_order():
    t = Transcript(windows=[Window(start_ms=0, end_ms=10_000)],
                   words=[VodWord(text="a", start_ms=1_000, end_ms=1_500),
                          VodWord(text="b", start_ms=6_000, end_ms=6_500)])
    out = build_caption_words([seg(0, 5_000, 7_000), seg(1, 0, 2_000)], t)
    assert as_tuples(out.words) == [("seg_00", 1_000, 1_500, "b"), ("seg_01", 1_000, 1_500, "a")]


def test_zero_length_word_gets_one_ms_and_never_leaves_its_segment():
    t = Transcript(windows=[Window(start_ms=0, end_ms=10_000)],
                   words=[VodWord(text="a", start_ms=1_500, end_ms=1_500),
                          VodWord(text="b", start_ms=1_999, end_ms=1_999),
                          VodWord(text="c", start_ms=2_000, end_ms=2_000)])
    out = build_caption_words([seg(0, 1_000, 2_000)], t)
    assert as_tuples(out.words) == [("seg_00", 500, 501, "a"), ("seg_00", 999, 1_000, "b")]


def test_tokens_join_into_one_word():
    asr = FakeAsr([w("502", 100, 300), w(",000", 300, 500, joins=True), w("y", 600, 700),
                   w("'all", 700, 900, joins=True), w("ok", 1_000, 1_200)])
    t = transcribe([(1_000, 3_000)], asr)
    out = build_caption_words([seg(0, 1_000, 3_000)], t)
    assert as_tuples(out.words) == [("seg_00", 100, 500, "502,000"), ("seg_00", 600, 900, "y'all"),
                                    ("seg_00", 1_000, 1_200, "ok")]


def test_joined_word_is_clipped_like_any_word():
    asr = FakeAsr([w("502", 100, 300), w(",000", 300, 500, joins=True)])
    out = build_caption_words([seg(0, 1_000, 1_400)], transcribe([(1_000, 3_000)], asr))
    assert as_tuples(out.words) == [("seg_00", 100, 400, "502,000")]


def test_token_never_joins_across_windows_or_onto_a_dropped_word():
    # A window's first word cannot join the last word of the window before it.
    scripts = iter([[RawWord("502", 0.8, 1.0)], [RawWord(",000", 0.0, 0.2, joins_previous=True)]])
    t = transcribe([(0, 1_000), (1_000, 2_000)], FakeAsr(lambda _p, _d: next(scripts)))
    assert [(x.text, x.joins_previous) for x in t.words] == [("502", False), (",000", False)]
    out = build_caption_words([seg(0, 0, 2_000)], t)
    assert [x.text for x in out.words] == ["502", ",000"]
    # normalize_words: the token after a dropped word does not join the word before that.
    words = normalize_words([RawWord("x", 0.0, 0.1), RawWord("", 0.1, 0.2), RawWord("y", 0.2, 0.3, joins_previous=True)],
                            duration_ms=1_000)
    assert [x.joins_previous for x in words] == [False, False]


def test_long_joined_text_is_cut_to_the_schema_limit():
    asr = FakeAsr([w("a" * 80, 0, 100), w("b" * 80, 100, 200, joins=True)])
    out = build_caption_words([seg(0, 0, 1_000)], transcribe([(0, 1_000)], asr))
    assert [len(x.text) for x in out.words] == [100]


def test_words_drop_into_a_valid_spec_and_compile():
    asr = FakeAsr([w("wait", 200, 600), w("what", 600, 1_000)])
    t = transcribe([(3_000, 6_000)], asr)
    out = build_caption_words([seg(0, 3_000, 5_000)], t)
    spec = make_spec("talking-head", [(3_000, 5_000)], words=out.word_dicts())
    assert [(e.first, e.end, e.text) for e in word_frames(spec)] == [(6, 18, "WAIT"), (18, 30, "WHAT")]


# --- T19: confirmed silence vs ASR failure ----------------------------------------------


def caption_lines(spec) -> list[str]:
    return [line for line in compile_ass(spec, FONT).splitlines() if ",Caption," in line]


def test_t19_silence_and_failure_give_no_captions_and_different_warnings():
    segments = [seg(0, 10_000, 30_000)]
    silent = build_caption_words(segments, transcribe([(5_000, 35_000)], FakeAsr([])))
    failed = build_caption_words(segments, transcribe([(5_000, 35_000)], FakeAsr(fail="model crashed")))
    for out in (silent, failed):
        assert out.words == ()
        spec = make_spec("talking-head", [(10_000, 30_000)], duration_ms=60_000, words=out.word_dicts())
        assert spec.captions.words == [] and caption_lines(spec) == []  # nothing invented
    [s] = silent.warnings
    [f] = failed.warnings
    assert (s.code, f.code) == (NO_SPEECH, ASR_FAILED)
    assert s.message != f.message
    assert "model crashed" in f.as_json()["detail"]
    assert s.as_json() == {"code": NO_SPEECH, "message": s.message}


def test_t19_speech_only_outside_the_clip_is_still_silence():
    t = transcribe([(0, 20_000)], FakeAsr([w("hello", 1_000, 1_500)]))
    out = build_caption_words([seg(0, 5_000, 15_000)], t)
    assert out.words == () and [x.code for x in out.warnings] == [NO_SPEECH]


def test_clip_outside_every_window_is_a_failure_not_silence():
    out = build_caption_words([seg(0, 50_000, 60_000)], transcribe([(0, 20_000)], FakeAsr([])))
    assert out.words == () and [(x.code, x.detail) for x in out.warnings] == [
        (ASR_FAILED, "Not inside any transcribed window.")]
    # No windows at all, e.g. every ASR call failed.
    out = build_caption_words([seg(0, 0, 10_000)], Transcript(windows=[], words=[]))
    assert [x.code for x in out.warnings] == [ASR_FAILED]


def test_partly_transcribed_clip_keeps_its_words_and_warns():
    # Two windows, the second failed: the clip's second segment has no transcript.
    asr_calls = iter([FakeAsr([w("hi", 100, 400)]), FakeAsr(fail="timeout")])
    done, failed = [], []
    for a, b in [(0, 10_000), (20_000, 30_000)]:
        try:
            done.append((a, b, next(asr_calls).transcribe(WAV, duration_ms=b - a)))
        except AsrError as e:
            failed.append((a, b, str(e)))
    t = Transcript.from_windows(done, failed=failed)
    out = build_caption_words([seg(0, 0, 5_000), seg(1, 22_000, 25_000)], t)
    assert as_tuples(out.words) == [("seg_00", 100, 400, "hi")]
    assert [(x.code, x.detail) for x in out.warnings] == [(ASR_PARTIAL, "timeout")]
    # Same, with no words in the covered part: still partial, never "no speech".
    out = build_caption_words([seg(0, 5_000, 8_000), seg(1, 22_000, 25_000)], t)
    assert out.words == () and [x.code for x in out.warnings] == [ASR_PARTIAL]


def test_detail_quotes_only_failures_that_overlap_the_clip():
    t = Transcript.from_windows([(0, 10_000, FakeAsr([]).transcribe(WAV, duration_ms=10_000))],
                                failed=[(10_000, 20_000, "near boom"), (50_000, 60_000, "far boom")])
    out = build_caption_words([seg(0, 5_000, 15_000)], t)
    assert [(x.code, x.detail) for x in out.warnings] == [(ASR_PARTIAL, "near boom")]
    out = build_caption_words([seg(0, 30_000, 40_000)], t)
    assert [(x.code, x.detail) for x in out.warnings] == [(ASR_FAILED, "Not inside any transcribed window.")]


def test_words_past_the_window_end_are_clipped_not_a_crash():
    # The WAV ran 40 ms past the window (audio frame rounding).
    r = FakeAsr([w("x", 9_990, 10_020), w("y", 10_020, 10_040), w("z", 10_040, 10_040, joins=True)]).transcribe(
        WAV, duration_ms=10_040)
    t = Transcript.from_windows([(0, 10_000, r)])
    assert [(x.text, x.start_ms, x.end_ms) for x in t.words] == [("x", 9_990, 10_000)]


def test_failed_window_cannot_overlap_a_transcribed_one():
    with pytest.raises(ValidationError, match="overlaps a transcribed window"):
        Transcript(windows=[Window(start_ms=0, end_ms=1_000)], words=[],
                   failed=[{"start_ms": 500, "end_ms": 1_500, "error": "x"}])


def test_windows_touching_end_to_end_cover_the_clip():
    t = transcribe([(0, 5_000), (5_000, 10_000)], FakeAsr([]))
    out = build_caption_words([seg(0, 2_000, 8_000)], t)
    assert [x.code for x in out.warnings] == [NO_SPEECH]


# --- Transcript validation -----------------------------------------------------------


@pytest.mark.parametrize("windows, words, match", [
    ([(0, 1_000), (500, 2_000)], [], "overlap"),
    ([(1_000, 2_000), (0, 500)], [], "order"),
    ([(0, 1_000)], [(900, 1_100)], "inside"),
    ([(0, 1_000), (2_000, 3_000)], [(1_200, 1_300)], "inside"),
    ([(0, 1_000)], [(500, 600), (400, 450)], "order"),
    ([(0, 1_000)], [(500, 600), (550, 650)], "order"),
])
def test_transcript_rejects_bad_windows_and_words(windows, words, match):
    with pytest.raises(ValidationError, match=match):
        Transcript(windows=[Window(start_ms=a, end_ms=b) for a, b in windows],
                   words=[VodWord(text="x", start_ms=a, end_ms=b) for a, b in words])


@pytest.mark.parametrize("a, b", [(1_000, 1_000), (2_000, 1_000), (-1, 10)])
def test_window_must_have_length(a, b):
    with pytest.raises(ValidationError):
        Window(start_ms=a, end_ms=b)


def test_window_first_word_cannot_join():
    with pytest.raises(ValidationError, match="first word"):
        Transcript(windows=[Window(start_ms=0, end_ms=1_000)],
                   words=[VodWord(text="x", start_ms=0, end_ms=10, joins_previous=True)])


def test_same_transcript_same_words():
    asr = FakeAsr([w("a", 0, 100), w("b", 100, 200, joins=True), w("c", 300, 400)])
    t = transcribe([(0, 1_000)], asr)
    segments = [seg(0, 0, 1_000)]
    assert build_caption_words(segments, t) == build_caption_words(segments, t)
