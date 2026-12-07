"""Face check for unknown streamers (docs/SPEC.md "Layout decision"), including T37.

T37  Unstable face detection -> safe fit, no guessed crop.
"""

import json

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app import facecheck
from app.facecheck import (Face, FaceCheck, evaluate, portrait_crop_size, run_face_check, sample_times,
                           seek_seconds)
from app.layout import SAFE_FIT, decide_layout
from app.schemas import Rect

W, H = 1920, 1080
CROP_W = (9 / 16) / (16 / 9)  # 0.3164 of a 16:9 frame


def face(x=0.45, y=0.40, w=0.12, h=0.22, c=0.85) -> Face:
    return Face(x, y, w, h, c)


def times(n: int) -> list[int]:
    return [1000 + 2000 * i for i in range(n)]


def check(frames: list[list[Face]], w: int = W, h: int = H) -> FaceCheck:
    return evaluate(times(len(frames)), frames, w, h)


def assert_safe_fit(fc: FaceCheck, code: str) -> None:
    assert not fc.ok and fc.code == code and fc.crop is None
    d = decide_layout(None, W, H, face_check=fc)
    assert d.preset == SAFE_FIT and d.code == code
    assert d.face_rect is None and d.game_rect is None  # no guessed crop
    assert fc.reason in d.reason


# --- sampling -------------------------------------------------------------

@pytest.mark.parametrize("start,end,n", [
    (0, 10_000, 5), (0, 4_000, 3), (0, 1_000, 3), (0, 7_999, 3), (0, 8_000, 4),
    (0, 60_000, 30), (0, 61_000, 30), (0, 90_000, 30), (5_000, 35_500, 15),
])
def test_one_frame_per_2s_between_3_and_30(start, end, n):
    ts = sample_times(start, end)
    assert len(ts) == n
    assert all(start <= t < end for t in ts) and ts == sorted(set(ts))
    assert sample_times(start, end) == ts  # deterministic


def test_samples_sit_at_slot_centres():
    assert sample_times(10_000, 20_000) == [11_000, 13_000, 15_000, 17_000, 19_000]
    assert sample_times(0, 3_000) == [500, 1_500, 2_500]


@pytest.mark.parametrize("start,end", [(5, 5), (10, 5), (-1, 5)])
def test_bad_interval_is_rejected(start, end):
    with pytest.raises(ValueError):
        sample_times(start, end)


def test_seek_is_by_timestamp_from_the_section_offset():
    # VOD time = offset_ms + file pts; -ss counts from the container start.
    assert seek_seconds(125_000, 120_000, 0.0) == 5.0
    assert seek_seconds(125_000, 120_000, 1.4) == pytest.approx(3.6)
    assert seek_seconds(120_000, 120_000, 1.4) == 0.0


@pytest.mark.parametrize("src,size", [
    ((1920, 1080), (CROP_W, 1.0)), ((1280, 720), (CROP_W, 1.0)), ((1080, 1080), (0.5625, 1.0)),
    ((1080, 1920), (1.0, 1.0)), ((1080, 2400), (1.0, (1080 / 2400) / (9 / 16))),
])
def test_portrait_crop_is_the_largest_9_16_window(src, size):
    w, h = portrait_crop_size(*src)
    assert w == pytest.approx(size[0]) and h == pytest.approx(size[1])
    assert (w * src[0]) / (h * src[1]) == pytest.approx(9 / 16)


# --- passing check -> talking-head -------------------------------------------

def test_stable_large_face_gives_talking_head_with_a_9_16_crop_around_it():
    frames = [[face(x=0.44 + 0.01 * (i % 3))] for i in range(15)]
    fc = check(frames)
    assert fc.ok and fc.code == "face_check" and fc.hits == 15
    crop = fc.crop
    assert crop.h == 1.0 and crop.w == pytest.approx(CROP_W, abs=1e-4)
    assert crop.x + crop.w <= 1 and crop.y + crop.h <= 1
    margin = facecheck.SAFE_MARGIN * crop.w
    for (f,) in frames:
        assert crop.x + margin <= f.x and f.x + f.w <= crop.x + crop.w - margin + 1e-4
    # Centred on the faces' union (0.44 .. 0.58).
    assert crop.x + crop.w / 2 == pytest.approx(0.51, abs=1e-3)

    d = decide_layout(None, W, H, face_check=fc)
    assert (d.preset, d.code) == ("talking-head", "face_check")
    assert d.face_rect == crop and d.game_rect is None
    assert "15 of 15" in d.reason
    out = json.loads(json.dumps(d.as_json()))
    assert out["face_check"]["frame_times_ms"] == times(15)
    assert out["face_check"]["crop"] == crop.model_dump()
    assert out["face_check"]["faces"][0] == [[0.44, 0.4, 0.12, 0.22, 0.85]]


def test_exactly_80_percent_passes():
    assert check([[face()]] * 12 + [[]] * 3).ok  # 12 of 15
    assert check([[face()]] * 4 + [[]]).ok  # 4 of 5
    assert check([[face()]] * 3).ok  # minimum sample


def test_a_small_second_face_does_not_count_as_another_face():
    fc = check([[face(), face(x=0.85, y=0.1, w=0.04, h=0.07)]] * 10)
    assert fc.ok


def test_low_confidence_detections_are_ignored():
    assert check([[face(), face(x=0.1, c=0.3)]] * 10).ok
    assert_safe_fit(check([[face(c=0.3)]] * 10), "face_too_few")


def test_face_near_the_edge_but_inside_the_margin_is_kept():
    fc = check([[face(x=0.03, w=0.12)]] * 5)
    assert fc.ok and fc.crop.x == 0.0


# --- T37: unstable or ambiguous -> safe fit, no crop --------------------------

def test_t37_flickering_detection_is_safe_fit():
    # Found in 11 of 15 frames (73 %).
    frames = [[face()] if i % 4 else [] for i in range(15)]
    fc = check(frames)
    assert fc.hits == 11
    assert_safe_fit(fc, "face_too_few")
    assert "11 of 15" in fc.reason and "4 had no face" in fc.reason


def test_t37_face_jumping_around_is_safe_fit():
    frames = [[face(x=0.1 if i % 2 else 0.7)] for i in range(10)]
    fc = check(frames)
    assert fc.hits == 10
    assert_safe_fit(fc, "face_out_of_bounds")


def test_t37_face_drifting_wider_than_the_crop_is_safe_fit():
    # Real W4-L1 sample: the streamer moved over 0.39..0.69 of the width in 42 s.
    frames = [[face(x=0.39, w=0.13)], [face(x=0.568, w=0.124)]] * 5
    assert_safe_fit(check(frames), "face_out_of_bounds")


def test_t37_two_large_faces_is_safe_fit():
    fc = check([[face(x=0.2), face(x=0.6)]] * 10)
    assert_safe_fit(fc, "face_too_few")
    assert "10 more than one large face" in fc.reason


def test_t37_small_facecam_is_safe_fit():
    # Corner facecam over gameplay: face ~0.08 of the frame height.
    fc = check([[face(x=0.8, y=0.75, w=0.045, h=0.08)]] * 10)
    assert_safe_fit(fc, "face_too_few")
    assert "10 only a small face" in fc.reason


def test_t37_no_face_is_safe_fit():
    assert_safe_fit(check([[]] * 10), "face_too_few")


def test_t37_face_cut_by_the_frame_edge_is_safe_fit():
    assert_safe_fit(check([[face(x=0.0, w=0.1)]] * 10), "face_out_of_bounds")


def test_t37_face_touching_top_of_frame_is_safe_fit():
    assert_safe_fit(check([[face(y=0.0)]] * 10), "face_out_of_bounds")


def test_vertical_source_crop_moves_vertically():
    # 1080x2400 is taller than 9:16: the crop is full width and centred on the face vertically.
    fc = check([[face(x=0.3, y=0.30, w=0.4, h=0.18)]] * 5, 1080, 2400)
    assert fc.ok and fc.crop.w == 1.0 and fc.crop.h < 1
    assert fc.crop.y < 0.30 and 0.48 < fc.crop.y + fc.crop.h


def test_evaluate_needs_one_list_per_frame():
    with pytest.raises(ValueError):
        evaluate([0, 1], [[]], W, H)
    with pytest.raises(ValueError):
        evaluate([], [], W, H)


# --- run_face_check failures never fail the clip ------------------------------

def test_no_detector_is_safe_fit_with_the_reason(tmp_path):
    fc = run_face_check(None, tmp_path / "missing.mp4", start_ms=0, end_ms=10_000, offset_ms=0, format_start_s=0,
                        src_w=W, src_h=H, work_dir=tmp_path, no_detector_reason="Apple Vision is not available.")
    assert_safe_fit(fc, "no_detector")
    assert fc.reason == "Apple Vision is not available."
    assert list(fc.frame_times_ms) == sample_times(0, 10_000)


def test_unreadable_video_is_safe_fit(tmp_path):
    class Never:
        def identity(self):
            return {"backend": "never"}

        def detect(self, png):
            raise AssertionError("no frames should reach the detector")

    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"not a video")
    fc = run_face_check(Never(), bad, start_ms=0, end_ms=6_000, offset_ms=0, format_start_s=0,
                        src_w=W, src_h=H, work_dir=tmp_path / "w")
    assert_safe_fit(fc, "face_check_failed")
    assert fc.detector == {"backend": "never"}


def test_default_detector_can_be_turned_off(monkeypatch):
    monkeypatch.setenv(facecheck.ENV_SWITCH, "0")
    with pytest.raises(facecheck.DetectorUnavailable, match="turned off"):
        facecheck.default_detector()


def test_profile_takes_precedence_over_the_face_check():
    from tests.unit.test_layout import profile
    fc = check([[face()]] * 5)
    d = decide_layout(profile(), W, H, face_check=fc)
    assert (d.preset, d.code) == ("stacked-facecam", "profile")


def test_crop_clamps_to_the_right_edge():
    fc = check([[face(x=0.86, w=0.1)]] * 5)
    assert fc.ok and fc.crop.x + fc.crop.w == pytest.approx(1.0, abs=1e-4) and fc.crop.x + fc.crop.w <= 1.0


@settings(max_examples=400, deadline=None)
@given(
    src=st.sampled_from([(1920, 1080), (1919, 1080), (1280, 720), (1080, 1080), (1440, 1080), (1080, 1920),
                         (1080, 2400), (3, 1000), (2560, 1080)]),
    boxes=st.lists(st.tuples(st.floats(0, 0.95), st.floats(0, 0.95), st.floats(0.01, 1), st.floats(0.01, 1),
                             st.floats(0, 1)), min_size=0, max_size=3),
    n=st.integers(3, 30),
)
def test_evaluate_never_raises_and_a_crop_always_holds_every_hit(src, boxes, n):
    faces = [Face(x, y, min(w, 1 - x), min(h, 1 - y), c) for x, y, w, h, c in boxes]
    fc = evaluate(times(n), [faces] * n, *src)
    if fc.crop is None:
        assert not fc.ok
        return
    crop = fc.crop
    assert Rect(**crop.model_dump()) == crop and crop.x + crop.w <= 1 and crop.y + crop.h <= 1
    assert (crop.w * src[0]) / (crop.h * src[1]) == pytest.approx(9 / 16, rel=2e-3)
    for f in faces:
        if f.confidence >= facecheck.MIN_CONFIDENCE and f.h >= facecheck.MIN_FACE_H:
            assert crop.x - 1e-4 <= f.x and f.x + f.w <= crop.x + crop.w + 1e-4
            assert crop.y - 1e-4 <= f.y and f.y + f.h <= crop.y + crop.h + 1e-4


def test_vision_boxes_are_flipped_to_top_left_and_clipped():
    # Vision: origin bottom-left. A face whose bottom edge is at 0.40 from the bottom, 0.22 tall,
    # has its top at 1 - 0.40 - 0.22 = 0.38 from the top.
    f = facecheck.vision_box_to_face(0.45, 0.40, 0.12, 0.22, 0.9)
    assert (f.x, f.y, f.w, f.h, f.confidence) == pytest.approx((0.45, 0.38, 0.12, 0.22, 0.9))
    # Partly outside the frame (Vision can return that): clipped.
    f = facecheck.vision_box_to_face(-0.05, 0.9, 0.2, 0.2, 0.8)
    assert (f.x, f.y, f.w, f.h) == pytest.approx((0.0, 0.0, 0.15, 0.1))
    assert facecheck.vision_box_to_face(1.1, 0.5, 0.1, 0.1, 0.9) is None
