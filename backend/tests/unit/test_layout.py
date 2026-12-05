"""Layout decision (docs/SPEC.md "Layout decision"), including T21."""

import json

import pytest

from app.layout import SAFE_FIT, aspect_matches, decide_layout, dump_rect, parse_rect, RectError
from app.models import StreamerProfile
from app.schemas import Rect

FACE = {"x": 0.776, "y": 0.704, "w": 0.208, "h": 0.278}
GAME = {"x": 0.0, "y": 0.0, "w": 0.75, "h": 1.0}


def profile(**kw) -> StreamerProfile:
    base = dict(id="prf_1", name="Lacy", face_rect=json.dumps(FACE), game_rect=json.dumps(GAME),
                source_width=1920, source_height=1080, default_preset="stacked-facecam", confirmed=True)
    base.update(kw)
    return StreamerProfile(**base)


def test_matching_profile_uses_its_preset_and_rects():
    d = decide_layout(profile(), 1920, 1080)
    assert d.preset == "stacked-facecam"
    assert d.code == "profile"
    assert d.face_rect == Rect(**FACE) and d.game_rect == Rect(**GAME)
    assert not d.is_fallback
    assert "not checked" in d.reason


@pytest.mark.parametrize("src", [(1080, 1920), (1440, 1080), (1920, 800), (2560, 1080)])
def test_t21_profile_vs_source_with_different_geometry_falls_back_with_reason(src):
    d = decide_layout(profile(), *src)
    assert d.preset == SAFE_FIT
    assert d.code == "geometry_mismatch"
    assert "1920x1080" in d.reason and f"{src[0]}x{src[1]}" in d.reason
    assert d.face_rect is None and d.game_rect is None
    assert d.profile_id == "prf_1"


def test_same_aspect_at_another_resolution_still_uses_the_profile():
    # Rects are normalized, so a 720p rendition of the same stream fits.
    assert decide_layout(profile(), 1280, 720).preset == "stacked-facecam"
    assert decide_layout(profile(), 1920, 1088).preset == "stacked-facecam"  # within 1 %


def test_no_profile_is_safe_fit_with_reason():
    d = decide_layout(None, 1920, 1080)
    assert (d.preset, d.code) == (SAFE_FIT, "no_profile")
    assert d.reason


def test_draft_profile_is_not_used():
    d = decide_layout(profile(confirmed=False), 1920, 1080)
    assert (d.preset, d.code) == (SAFE_FIT, "profile_draft")


def test_profile_without_source_size_falls_back():
    assert decide_layout(profile(source_width=None), 1920, 1080).code == "profile_no_size"


def test_frames_disagree_falls_back_and_agree_is_used():
    assert decide_layout(profile(), 1920, 1080, frames_agree=False).code == "frames_disagree"
    d = decide_layout(profile(), 1920, 1080, frames_agree=True)
    assert d.preset == "stacked-facecam" and "not checked" not in d.reason


def test_missing_rect_for_preset_falls_back():
    d = decide_layout(profile(game_rect=None), 1920, 1080)
    assert (d.preset, d.code) == (SAFE_FIT, "profile_missing_rect")
    assert "game_rect" in d.reason


def test_talking_head_needs_only_a_face():
    d = decide_layout(profile(default_preset="talking-head", game_rect=None), 1920, 1080)
    assert d.preset == "talking-head" and d.face_rect == Rect(**FACE) and d.game_rect is None


def test_preset_is_inferred_from_rects_when_unset():
    assert decide_layout(profile(default_preset=None), 1920, 1080).preset == "stacked-facecam"
    assert decide_layout(profile(default_preset=None, game_rect=None), 1920, 1080).preset == "talking-head"
    assert decide_layout(profile(default_preset=None, face_rect=None, game_rect=None), 1920, 1080).code == \
        "profile_safe_fit"


def test_profile_that_chose_safe_fit():
    assert decide_layout(profile(default_preset="safe-fit-blur"), 1920, 1080).code == "profile_safe_fit"


@pytest.mark.parametrize("raw", [
    "not json",
    json.dumps({"x": 0.9, "y": 0, "w": 0.2, "h": 0.5}),  # out of bounds
    json.dumps({"x": 0, "y": 0, "w": 0, "h": 0.5}),  # zero area
    json.dumps({"x": 0, "y": 0, "w": 0.5, "h": 0.5, "z": 1}),  # unknown field
    json.dumps({"x": float("nan"), "y": 0, "w": 0.5, "h": 0.5}),
])
def test_corrupt_stored_rect_falls_back_instead_of_crashing(raw):
    d = decide_layout(profile(face_rect=raw), 1920, 1080)
    assert (d.preset, d.code) == (SAFE_FIT, "profile_bad_rect")


def test_rect_smaller_than_two_pixels_falls_back():
    tiny = json.dumps({"x": 0.5, "y": 0.5, "w": 0.0004, "h": 0.1})
    assert decide_layout(profile(face_rect=tiny), 1920, 1080).code == "profile_bad_rect"


def test_bad_source_size_is_a_programming_error():
    with pytest.raises(ValueError):
        decide_layout(profile(), 0, 1080)


def test_rect_round_trip_and_aspect():
    r = Rect(**FACE)
    assert parse_rect(dump_rect(r)) == r
    assert parse_rect(None) is None and dump_rect(None) is None
    with pytest.raises(RectError):
        parse_rect("[]")
    assert aspect_matches(1920, 1080, 1280, 720)
    assert not aspect_matches(1920, 1080, 1080, 1920)
    assert not aspect_matches(0, 1080, 1280, 720)


def test_as_json_is_serializable():
    d = decide_layout(profile(), 1920, 1080)
    out = json.loads(json.dumps(d.as_json()))
    assert out["preset"] == "stacked-facecam" and out["face_rect"] == FACE
