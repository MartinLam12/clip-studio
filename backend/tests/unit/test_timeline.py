from dataclasses import dataclass

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.timeline import (
    FPS,
    TimelineError,
    ZeroFrameSegmentError,
    build_timeline,
    ms_to_frame,
    source_to_output_ms,
    total_frames,
)


@dataclass(frozen=True)
class Seg:
    id: str
    source_in_ms: int
    source_out_ms: int


def segments_from_durations(durations: list[int], gap_ms: int = 1000) -> list[Seg]:
    segs, t = [], 0
    for i, d in enumerate(durations):
        segs.append(Seg(f"s{i}", t, t + d))
        t += d + gap_ms
    return segs


# T01 ----------------------------------------------------------------------


def test_t01_two_segments_map_source_to_output():
    tl = build_timeline([Seg("a", 10_000, 20_000), Seg("b", 30_000, 40_000)])
    expected = {
        10_000: 0,
        19_000: 9_000,
        20_000: None,  # half-open: the out point is not in the segment
        25_000: None,  # in the gap
        30_000: 10_000,
        35_000: 15_000,
        40_000: None,
    }
    for source_ms, output_ms in expected.items():
        assert source_to_output_ms(tl, source_ms) == output_ms, source_ms


def test_t01_reordered_segments_follow_list_order():
    tl = build_timeline([Seg("b", 30_000, 40_000), Seg("a", 10_000, 20_000)])
    assert source_to_output_ms(tl, 30_000) == 0
    assert source_to_output_ms(tl, 10_000) == 10_000


# T02 ----------------------------------------------------------------------


def _assert_quantization(durations: list[int]) -> None:
    tl = build_timeline(segments_from_durations(durations))
    frame_ms_x1000 = 1000  # compare in units of ms*FPS to stay in integers
    for e in tl:
        assert e.frame_count >= 1
        # |frame/FPS - ms/1000| <= half a frame  <=>  |frame*1000 - ms*FPS| <= 500
        assert abs(e.end_frame * frame_ms_x1000 - e.output_end_ms * FPS) <= 500
        assert abs(e.start_frame * frame_ms_x1000 - e.output_start_ms * FPS) <= 500
    for prev, nxt in zip(tl, tl[1:]):
        assert nxt.start_frame == prev.end_frame  # contiguous, no gaps or overlaps
    assert sum(e.frame_count for e in tl) == total_frames(tl)


def test_t02_sixteen_fractional_cuts_stay_within_half_a_frame():
    # 1017 ms = 30.51 frames: every boundary is fractional. Rounding each
    # duration would give 31 frames x 16 = 496, ~7.8 frames (260 ms) off.
    durations = [1017] * 16
    _assert_quantization(durations)
    tl = build_timeline(segments_from_durations(durations))
    assert total_frames(tl) == ms_to_frame(16 * 1017) == 488


@settings(max_examples=500)
@given(st.lists(st.integers(min_value=34, max_value=10_000), min_size=1, max_size=16))
def test_t02_property_cumulative_error_bounded(durations):
    # Any duration longer than one frame (33.3 ms) always gets >= 1 frame.
    _assert_quantization(durations)


def test_t02_zero_frame_segment_rejected():
    # 0-10 ms rounds to frames 0..0.
    with pytest.raises(ZeroFrameSegmentError) as exc:
        build_timeline([Seg("tiny", 0, 10), Seg("ok", 1000, 2000)])
    assert exc.value.segment_id == "tiny"


def test_ms_to_frame_rounds_half_up():
    assert ms_to_frame(0) == 0
    assert ms_to_frame(50) == 2  # exactly 1.5 frames -> 2
    assert ms_to_frame(16) == 0  # 0.48 frames
    assert ms_to_frame(17) == 1  # 0.51 frames


def test_inverted_segment_rejected():
    with pytest.raises(TimelineError):
        build_timeline([Seg("x", 2000, 1000)])
