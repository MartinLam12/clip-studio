"""W3-S3: windows-only ASR, boundary refinement, selection cap (docs/SPEC.md "Moment scoring").

T30: refinement near VOD start and end -> clamped to window and VOD; 10-90 s; deduplicated again.
Plus: ASR only on +-60 s windows around candidates (merged), none without candidates;
selection keeps up to 12 by stable rank and never pads.
"""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from app.analysis import select as sl
from app.analysis.asr import AsrWord, FakeAsr
from app.analysis.score import Candidate
from app.caption_words import Transcript

S = 1000
H = 3600 * S


def cand(rank: int, peak: int, duration: int, score: float = 2.0) -> Candidate:
    return Candidate(rank, max(0, peak - 15 * S), min(duration, peak + 15 * S), peak, score)


def words_at(spec: list[tuple[str, int, int]]) -> list[AsrWord]:
    return [AsrWord(text=t, start_ms=a, end_ms=b) for t, a, b in spec]


def transcript_for(windows: list[tuple[int, int]], words: list[tuple[str, int, int]]) -> Transcript:
    """Run FakeAsr per window, as the transcribe stage would, with VOD-time words."""
    results = []
    for a, b in windows:
        inside = [(t, s - a, e - a) for t, s, e in words if a <= s and e <= b]
        res = FakeAsr(words_at(inside)).transcribe(None, duration_ms=b - a)  # type: ignore[arg-type]
        results.append((a, b, res))
    return Transcript.from_windows(results)


def sentence(words: list[str], start: int, step: int = 400, dur: int = 300) -> list[tuple[str, int, int]]:
    return [(w, start + i * step, start + i * step + dur) for i, w in enumerate(words)]


# ---------------------------------------------------------------- ASR windows

def test_asr_windows_only_around_candidates_merged_and_clamped():
    d = 2 * H
    cs = [cand(1, 1000 * S, d), cand(2, 1050 * S, d), cand(3, 10 * S, d), cand(4, d - 5 * S, d)]
    w = sl.asr_windows(cs, d)
    assert w == [(0, 85 * S), (925 * S, 1125 * S), (d - 80 * S, d)]
    assert sum(b - a for a, b in w) < d / 10  # never the whole VOD


def test_no_candidates_means_no_asr():
    calls = []
    t = sl.transcribe_candidates([], H, lambda w: calls.append(w))  # type: ignore[arg-type,return-value]
    assert calls == [] and t == Transcript(windows=(), words=())
    assert sl.select([], t, H) == []


def test_asr_runs_once_on_candidate_windows_only():
    d = H
    cs = [cand(2, 1800 * S, d), cand(1, 600 * S, d)]
    fake = FakeAsr(words_at([("hi.", 1000, 1300)]))
    seen = []

    def run_asr(windows):
        seen.append(list(windows))
        return Transcript.from_windows([(a, b, fake.transcribe(None, duration_ms=b - a)) for a, b in windows])  # type: ignore[arg-type]

    t = sl.transcribe_candidates(cs, d, run_asr)
    assert seen == [[(525 * S, 675 * S), (1725 * S, 1875 * S)]]
    assert [c[1] for c in fake.calls] == [150 * S, 150 * S]
    assert [w.start_ms for w in t.words] == [526 * S, 1726 * S]


def test_asr_result_outside_planned_windows_is_rejected():
    import pytest
    d = H
    bad = Transcript.from_windows([], failed=[(0, 10 * S, "x")])
    with pytest.raises(ValueError, match="outside the planned windows"):
        sl.transcribe_candidates([cand(1, 600 * S, d)], d, lambda w: bad)


def test_pipeline_merge_windows_is_the_same_function():
    from app import pipeline
    assert pipeline.merge_windows is sl.merge_windows


# ---------------------------------------------------------------- boundaries

def test_boundaries_from_sentences_and_pauses():
    t = transcript_for([(0, 60 * S)], [
        ("hello", 1000, 1300), ("there.", 1400, 1700),   # sentence end
        ("so", 1800, 2000), ("anyway", 2100, 2400),       # pause after (gap 2.6 s)
        ("Wait", 5000, 5200), ("what?!", 5300, 5600),
    ])
    starts, ends = sl.boundaries(t)
    assert [(b.ms, b.kind) for b in starts] == [(1000 - sl.LEAD_MS, "pause"), (1800 - 50, "sentence"),
                                                (5000 - sl.LEAD_MS, "pause")]
    assert [(b.ms, b.kind) for b in ends] == [(1700 + 50, "sentence"), (2400 + sl.TAIL_MS, "pause"),
                                              (5600 + sl.TAIL_MS, "sentence")]


def test_joined_tokens_are_one_word():
    fake = FakeAsr([
        AsrWord(text="502", start_ms=1000, end_ms=1200),
        AsrWord(text=",000.", start_ms=1200, end_ms=1500, joins_previous=True),
        AsrWord(text="next", start_ms=1600, end_ms=1800),
    ])
    t = Transcript.from_windows([(0, 10 * S, fake.transcribe(None, duration_ms=10 * S))])  # type: ignore[arg-type]
    starts, ends = sl.boundaries(t)
    assert 1200 - sl.LEAD_MS not in [b.ms for b in starts]
    assert [b.ms for b in ends if b.ms < 1600] == [1550]


# ---------------------------------------------------------------- refine

def test_refine_snaps_to_nearest_boundaries():
    d = H
    c = cand(1, 600 * S, d)  # [585, 615] s
    words = (sentence(["We", "go", "now."], 582 * S) + sentence(["Big", "fight", "here."], 590 * S)
             + sentence(["Done", "deal."], 613 * S) + sentence(["Later."], 630 * S))
    w = sl.asr_windows([c], d)
    r = sl.refine(c, transcript_for(w, words), w[0], d)
    assert r is not None
    assert r.start_ms == 582 * S - sl.LEAD_MS and r.start_kind == "pause"
    assert r.end_ms == 613 * S + 700 + sl.TAIL_MS and r.end_kind == "sentence"  # "deal." ends at 613.7 s
    assert r.candidate_id == c.id and r.peak_ms == c.peak_ms


def test_refine_without_words_keeps_edges():
    d = H
    c = cand(1, 600 * S, d)
    w = sl.asr_windows([c], d)
    r = sl.refine(c, Transcript(windows=(), words=()), w[0], d)
    assert (r.start_ms, r.end_ms, r.start_kind, r.end_kind) == (c.start_ms, c.end_ms, "none", "none")


def test_t30_near_vod_start_clamped_and_lengthened():
    d = H
    c = cand(1, 2500, d)  # [0, 17.5 s]: shorter than the 20 s default
    w = sl.asr_windows([c], d)
    r = sl.refine(c, Transcript(windows=(), words=()), w[0], d)
    assert r.start_ms == 0 and r.end_ms == 20 * S


def test_t30_near_vod_start_snaps_to_boundaries():
    d = H
    c = cand(1, 2500, d)  # [0, 17.5 s]
    words = (sentence(["Okay", "let's", "go."], 1000) + sentence(["That", "was", "insane."], 21 * S)
             + sentence(["next"], 30 * S))
    w = sl.asr_windows([c], d)
    r = sl.select([c], transcript_for(w, words), d)[0]
    # "That" starts after a sentence but past the peak, so the start can't use it.
    assert (r.start_ms, r.start_kind) == (1000 - sl.LEAD_MS, "pause")
    assert (r.end_ms, r.end_kind) == (21 * S + 1100 + sl.TAIL_MS, "sentence")


def test_t30_near_vod_end_clamped_and_lengthened():
    d = 1000 * S + 1234
    c = cand(1, d - 2500, d)  # [d-17.5 s, d]
    w = sl.asr_windows([c], d)
    words = (sentence(["one", "two."], d - 40 * S) + sentence(["Here", "we", "go."], d - 22 * S)
             + sentence(["three", "four"], d - 1500))
    r = sl.select([c], transcript_for(w, words), d)[0]
    assert (r.start_ms, r.start_kind) == (d - 22 * S - sl.LEAD_MS, "sentence")
    assert (r.end_ms, r.end_kind) == (d - 800 + sl.TAIL_MS, "pause")  # 800 ms gap to the VOD end


def test_t30_near_vod_end_no_words_lengthens_inside_vod():
    d = 1000 * S + 1234
    c = cand(1, d - 2500, d)
    w = sl.asr_windows([c], d)
    r = sl.refine(c, Transcript(windows=(), words=()), w[0], d)
    assert (r.start_ms, r.end_ms) == (d - 20 * S, d)


def test_t30_near_vod_end_deduplicated_again():
    d = 1000 * S
    a, b = cand(1, d - 2500, d, 3.0), cand(2, d - 17_500, d, 2.0)  # [d-17.5, d], [d-32.5, d-2.5]
    assert sl.iou((a.start_ms, a.end_ms), (b.start_ms, b.end_ms)) < 0.5  # rank() keeps both
    out = sl.select([a, b], Transcript(windows=(), words=()), d)
    # a grows to [d-20, d] for the 20 s default, which overlaps b at IoU 17.5/32.5.
    assert [(x.candidate_id, x.start_ms, x.end_ms) for x in out] == [(a.id, d - 20 * S, d)]


def test_failed_asr_window_keeps_edges_inside_plan():
    d = H
    c = cand(1, 600 * S, d)
    (w,) = sl.asr_windows([c], d)
    t = Transcript.from_windows([], failed=[(w[0], w[1], "boom")])
    r = sl.select([c], t, d)[0]
    assert (r.start_ms, r.end_ms, r.start_kind, r.end_kind) == (c.start_ms, c.end_ms, "none", "none")


def test_t30_boundary_outside_window_is_not_used():
    d = H
    c = cand(1, 600 * S, d)  # [585, 615]
    narrow = (584 * S, 616 * S)
    words = sentence(["far", "away."], 571 * S) + sentence(["Close", "one."], 586 * S)
    t = transcript_for([(560 * S, 640 * S)], words)
    r = sl.refine(c, t, narrow, d)
    assert r.start_ms >= narrow[0] and r.end_ms <= narrow[1]
    assert r.start_ms == 586 * S - sl.LEAD_MS


def test_t30_vod_too_short_for_a_clip_drops_candidate():
    d = 8 * S
    c = cand(1, 4 * S, d)
    w = sl.asr_windows([c], d)
    assert sl.refine(c, Transcript(windows=(), words=()), w[0], d) is None
    assert sl.select([c], Transcript(windows=(), words=()), d) == []


def test_t30_short_vod_allows_10_s_minimum():
    d = 12 * S
    c = cand(1, 6 * S, d)
    w = sl.asr_windows([c], d)
    r = sl.refine(c, Transcript(windows=(), words=()), w[0], d)
    assert (r.start_ms, r.end_ms) == (0, d)


def test_t30_deduplicated_again_after_refinement():
    d = H
    # IoU of the raw candidates: [585,615] vs [597,627] -> 18/42 < 0.5, both kept by rank().
    a, b = cand(1, 600 * S, d, 3.0), cand(2, 612 * S, d, 2.0)
    words = sentence(["Start", "of", "it."], 586 * S) + sentence(["End", "here."], 624 * S)
    w = sl.asr_windows([a, b], d)
    out = sl.select([a, b], transcript_for(w, words), d)
    assert [x.candidate_id for x in out] == [a.id]
    assert out[0].rank == 1


@settings(max_examples=200, deadline=None)
@given(
    d=st.integers(5 * S, 3 * 600 * S),
    peaks=st.lists(st.integers(0, 3 * 600 * S), min_size=1, max_size=25),
    gaps=st.lists(st.integers(50, 4000), min_size=0, max_size=400),
    ends=st.lists(st.booleans(), min_size=400, max_size=400),
    excl=st.one_of(st.none(), st.tuples(st.integers(0, 3 * 600 * S), st.integers(1, 60 * S))),
)
def test_t30_invariants(d, peaks, gaps, ends, excl):
    cs = [cand(i + 1, min(p, d - 1), d, 10.0 - i * 0.01) for i, p in enumerate(peaks)]
    windows = sl.asr_windows(cs, d)
    words, t = [], 0
    for i, g in enumerate(gaps):
        t += g
        if t + 200 > d:
            break
        words.append((f"w{i}" + ("." if ends[i] else ""), t, t + 200))
        t += 200
    tr = transcript_for(windows, words)
    exclusions = [] if excl is None else [(excl[0], excl[0] + excl[1])]
    out = sl.select(cs, tr, d, exclusions=exclusions)
    again = sl.select(list(reversed(cs)), tr, d, exclusions=exclusions)
    assert out == again
    assert len(out) <= sl.MAX_SELECTED
    by_id = {c.id: c for c in cs}
    for r in out:
        c = by_id[r.candidate_id]
        win = next((w.start_ms, w.end_ms) for w in tr.windows if w.start_ms <= c.start_ms and c.end_ms <= w.end_ms)
        assert all(not (a < r.end_ms and r.start_ms < b) for a, b in exclusions)
        assert 0 <= r.start_ms < r.end_ms <= d
        assert win[0] <= r.start_ms and r.end_ms <= win[1]
        assert sl.MIN_LEN_MS <= r.end_ms - r.start_ms <= sl.MAX_LEN_MS
        assert abs(r.start_ms - c.start_ms) <= sl.SNAP_MS and abs(r.end_ms - c.end_ms) <= sl.SNAP_MS
        assert r.start_ms <= r.peak_ms <= r.end_ms
    for i, x in enumerate(out):
        for y in out[i + 1:]:
            assert sl.iou((x.start_ms, x.end_ms), (y.start_ms, y.end_ms)) < 0.5
    assert [r.rank for r in out] == list(range(1, len(out) + 1))


# ---------------------------------------------------------------- select

def test_select_caps_at_12_in_rank_order_and_never_pads():
    d = 4 * H
    cs = [cand(i + 1, (i + 1) * 300 * S, d, 20.0 - i) for i in range(20)]
    out = sl.select(cs, Transcript(windows=(), words=()), d)
    assert [r.candidate_id for r in out] == [c.id for c in cs[:12]]
    assert [r.rank for r in out] == list(range(1, 13))
    few = sl.select(cs[:3], Transcript(windows=(), words=()), d)
    assert len(few) == 3


def test_select_order_follows_rank_not_input_order():
    d = 4 * H
    cs = [cand(i + 1, (i + 1) * 300 * S, d, 20.0 - i) for i in range(5)]
    out = sl.select(list(reversed(cs)), Transcript(windows=(), words=()), d)
    assert [r.candidate_id for r in out] == [c.id for c in cs]


def test_select_exclusions_drop_overlapping_clips():
    d = H
    a, b = cand(1, 600 * S, d, 3.0), cand(2, 1200 * S, d, 2.0)
    out = sl.select([a, b], Transcript(windows=(), words=()), d, exclusions=[(580 * S, 1000 * S)])
    assert [r.candidate_id for r in out] == [b.id]
    # any overlap excludes: a [585, 615] touches 1 s of the stretch
    out = sl.select([a, b], Transcript(windows=(), words=()), d, exclusions=[(570 * S, 586 * S)])
    assert [r.candidate_id for r in out] == [b.id]
    # an excluded clip does not suppress a lower-ranked overlapping one (IoU 0.5 with a)
    c = cand(3, 610 * S, d, 1.5)  # [595, 625]
    out = sl.select([a, c], Transcript(windows=(), words=()), d, exclusions=[(570 * S, 590 * S)])
    assert [r.candidate_id for r in out] == [c.id]


def test_select_json_shape():
    d = H
    out = sl.select([cand(1, 600 * S, d)], Transcript(windows=(), words=()), d)
    j = out[0].to_json()
    assert j == {"rank": 1, "candidate_id": "cand_600000", "start_ms": 585 * S, "end_ms": 615 * S,
                 "peak_ms": 600 * S, "score": 2.0, "start_kind": "none", "end_kind": "none",
                 "candidate_start_ms": 585 * S, "candidate_end_ms": 615 * S, "signoffs": 0}
