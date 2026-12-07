"""W4-X3: near-duplicate rule (docs/SPEC.md "Moment scoring > Select").

After refinement, a candidate that overlaps any higher-ranked *selected* clip
by more than 5 s (configurable) is rejected, on top of the IoU >= 0.5 rule.
Adjacent clips with no or small overlap stay.
"""

from __future__ import annotations

import pytest

from app.analysis import select as sl
from app.analysis.score import Candidate
from app.caption_words import Transcript
from tests.unit.test_select import H, S, cand, sentence, transcript_for

# VOD 2949545691 (gen_02e7f3b8f659288a): the refined clips 1, 2, 4, 5 of the
# W3 run, all in 2:52:12-2:53:32. (old rank, start, end, peak, score)
VOD_MS = 10_552_082
STRETCH = [
    (1, 10_381_130, 10_412_500, 10_397_500, 2.79),
    (2, 10_366_130, 10_397_500, 10_382_500, 2.69),
    (4, 10_356_450, 10_376_860, 10_362_500, 2.44),
    (5, 10_332_500, 10_365_580, 10_347_500, 2.39),
]


def _no_words(cands: list[Candidate], d: int) -> Transcript:
    """Transcribed windows without speech: refinement keeps every edge where it is."""
    return transcript_for(sl.asr_windows(cands, d), [])


def test_defaults():
    assert sl.MAX_OVERLAP_MS == 5_000
    assert sl.MAX_OVERLAP_ENV == "CLIPSTUDIO_MAX_OVERLAP_S"


@pytest.mark.parametrize("env, want", [
    ({}, 5_000),
    ({"CLIPSTUDIO_MAX_OVERLAP_S": "8"}, 8_000),
    ({"CLIPSTUDIO_MAX_OVERLAP_S": " 2.5 "}, 2_500),
    ({"CLIPSTUDIO_MAX_OVERLAP_S": "0"}, 0),
    ({"CLIPSTUDIO_MAX_OVERLAP_S": ""}, None),  # set but empty: rule off
    ({"CLIPSTUDIO_MAX_OVERLAP_S": "  "}, None),
])
def test_max_overlap_setting(env, want):
    assert sl.max_overlap_setting(env) == want


@pytest.mark.parametrize("raw", ["-1", "five", "nan", "inf", "1e400"])
def test_max_overlap_setting_rejects_bad_values(raw):
    with pytest.raises(ValueError, match="CLIPSTUDIO_MAX_OVERLAP_S"):
        sl.max_overlap_setting({sl.MAX_OVERLAP_ENV: raw})


def test_overlap_ms():
    assert sl.overlap_ms((0, 10), (10, 20)) == 0
    assert sl.overlap_ms((0, 10), (20, 30)) == 0
    assert sl.overlap_ms((0, 10), (4, 30)) == 6
    assert sl.overlap_ms((0, 100), (40, 50)) == 10


def test_vod_2949545691_stretch_keeps_clips_1_and_4():
    """The 2:52:12-2:53:32 stretch: #2 overlaps #1 by 16.4 s and #5 overlaps #4 by 9.1 s.

    #4 overlaps #2 by 10.7 s, but #2 is not selected, so #4 stays (it touches
    nothing kept: it ends 4.3 s before #1 starts)."""
    cs = [Candidate(i, s, e, p, sc) for i, (_, s, e, p, sc) in enumerate(STRETCH, 1)]
    t = _no_words(cs, VOD_MS)
    # refinement leaves the intervals as they were stored
    plain = sl.select(cs, t, VOD_MS, signoff_phrases=(), max_overlap_ms=None)
    assert [(p.start_ms, p.end_ms) for p in plain] == [(s, e) for _, s, e, _, _ in STRETCH]  # IoU alone keeps all 4
    out = sl.select(cs, t, VOD_MS, signoff_phrases=())
    assert [p.peak_ms for p in out] == [10_397_500, 10_362_500]  # old #1 and #4
    assert [p.rank for p in out] == [1, 2]
    assert sl.overlap_ms((10_381_130, 10_412_500), (10_366_130, 10_397_500)) == 16_370
    assert sl.overlap_ms((10_356_450, 10_376_860), (10_332_500, 10_365_580)) == 9_130


@pytest.mark.parametrize("gap_ms, kept", [
    (5_000, 2),   # adjacent with a gap
    (0, 2),       # touching
    (-3_000, 2),  # 3 s overlap
    (-5_000, 2),  # exactly 5 s: not "more than"
    (-5_001, 1),  # just over
    (-12_000, 1),
])
def test_small_overlap_stays_large_overlap_goes(gap_ms, kept):
    d = H
    a = Candidate(1, 1000 * S, 1030 * S, 1015 * S, 3.0)
    b_start = a.end_ms + gap_ms
    b = Candidate(2, b_start, b_start + 30 * S, b_start + 15 * S, 2.0)
    out = sl.select([a, b], _no_words([a, b], d), d, signoff_phrases=())
    assert len(out) == kept
    assert out[0].peak_ms == a.peak_ms


def test_only_selected_clips_count():
    """A rejected clip does not block the next one: A kept, B overlaps A (dropped), C overlaps only B (kept)."""
    d = H
    a = Candidate(1, 1000 * S, 1030 * S, 1015 * S, 3.0)
    b = Candidate(2, 1020 * S, 1050 * S, 1035 * S, 2.5)  # 10 s over A
    c = Candidate(3, 1040 * S, 1070 * S, 1055 * S, 2.0)  # 10 s over B, 0 over A
    out = sl.select([a, b, c], _no_words([a, b, c], d), d, signoff_phrases=())
    assert [p.peak_ms for p in out] == [a.peak_ms, c.peak_ms]
    assert [p.rank for p in out] == [1, 2]


def test_lower_rank_is_the_one_rejected_even_if_it_comes_first_in_time():
    d = H
    late = Candidate(1, 1020 * S, 1050 * S, 1035 * S, 3.0)
    early = Candidate(2, 1000 * S, 1030 * S, 1015 * S, 2.0)  # 10 s over the higher-ranked one
    out = sl.select([early, late], _no_words([early, late], d), d, signoff_phrases=())
    assert [p.peak_ms for p in out] == [late.peak_ms]


def test_configurable_threshold_and_off():
    d = H
    a = Candidate(1, 1000 * S, 1030 * S, 1015 * S, 3.0)
    b = Candidate(2, 1022 * S, 1052 * S, 1037 * S, 2.0)  # 8 s over A, IoU 8/52
    t = _no_words([a, b], d)
    assert len(sl.select([a, b], t, d, signoff_phrases=())) == 1
    assert len(sl.select([a, b], t, d, signoff_phrases=(), max_overlap_ms=8_000)) == 2
    assert len(sl.select([a, b], t, d, signoff_phrases=(), max_overlap_ms=7_999)) == 1
    assert len(sl.select([a, b], t, d, signoff_phrases=(), max_overlap_ms=None)) == 2
    assert len(sl.select([a, b], t, d, signoff_phrases=(), max_overlap_ms=0)) == 1


def test_zero_allows_touching_clips():
    d = H
    a = Candidate(1, 1000 * S, 1030 * S, 1015 * S, 3.0)
    b = Candidate(2, 1030 * S, 1060 * S, 1045 * S, 2.0)
    assert len(sl.select([a, b], _no_words([a, b], d), d, signoff_phrases=(), max_overlap_ms=0)) == 2


def test_iou_rule_still_applies_when_overlap_rule_is_off():
    d = H
    a = Candidate(1, 1000 * S, 1030 * S, 1015 * S, 3.0)
    b = Candidate(2, 1005 * S, 1035 * S, 1020 * S, 2.0)  # IoU 25/35
    out = sl.select([a, b], _no_words([a, b], d), d, signoff_phrases=(), max_overlap_ms=None)
    assert [p.peak_ms for p in out] == [a.peak_ms]


@pytest.mark.parametrize("bad", [-1, 1.5, True, "5000"])
def test_bad_max_overlap_argument(bad):
    with pytest.raises(ValueError):
        sl.select([], Transcript(windows=(), words=()), H, max_overlap_ms=bad)


def test_overlap_is_measured_after_refinement():
    """Raw candidates overlap by 10 s; refinement moves both to one sentence break, so both stay."""
    d = H
    a = cand(1, 1015 * S, d)  # 1000-1030
    b = cand(2, 1035 * S, d)  # 1020-1050: 10 s over a before refinement
    assert sl.overlap_ms((a.start_ms, a.end_ms), (b.start_ms, b.end_ms)) == 10_000
    # continuous speech 990-1060 s, sentences ending at 1002.3, 1024.3 and 1046.3 s
    ends = {1002 * S, 1024 * S, 1046 * S}
    words = [("w." if s in ends else "w", s, s + 300) for s in range(990 * S, 1060 * S + 1, 400)]
    t = transcript_for(sl.asr_windows([a, b], d), words)
    out = sl.select([a, b], t, d, signoff_phrases=())
    assert [(p.start_ms, p.end_ms) for p in out] == [(1_002_350, 1_024_350), (1_024_350, 1_046_350)]


def test_rejected_near_duplicate_frees_a_slot_under_the_cap():
    d = 10 * H
    a = Candidate(1, 1000 * S, 1030 * S, 1015 * S, 3.0)
    b = Candidate(2, 1020 * S, 1050 * S, 1035 * S, 2.5)  # near-duplicate of a
    c = Candidate(3, 5000 * S, 5030 * S, 5015 * S, 2.0)
    out = sl.select([a, b, c], _no_words([a, b, c], d), d, signoff_phrases=(), max_selected=2)
    assert [p.peak_ms for p in out] == [a.peak_ms, c.peak_ms]


def test_outro_clip_is_the_one_rejected():
    """Outro penalty runs first: a demoted outro clip that overlaps a clean one is the one that goes."""
    d = H
    outro = Candidate(1, 1000 * S, 1030 * S, 1015 * S, 3.0)
    clean = Candidate(2, 1020 * S, 1050 * S, 1035 * S, 2.0)  # 10 s over the outro clip
    words = sentence(["goodnight", "chat.", "goodnight."], 1001 * S, step=3_000)  # inside outro only
    t = transcript_for(sl.asr_windows([outro, clean], d), words)
    out = sl.select([outro, clean], t, d)
    assert [p.peak_ms for p in out] == [clean.peak_ms]
