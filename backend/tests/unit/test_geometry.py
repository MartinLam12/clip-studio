import pytest

from app.geometry import NormRect, PixelRect, cover_crop, round_even, to_pixels


# T05 ----------------------------------------------------------------------


def test_t05_stacked_gameplay_cover_crop():
    crop = cover_crop(1920, 1080, 1080, 1190)
    assert crop.w == pytest.approx(0.51, abs=0.005)
    assert crop.h == 1.0
    assert crop.x == pytest.approx((1 - crop.w) / 2)  # centred: left edge ~0.245
    assert crop.x + crop.w / 2 == pytest.approx(0.5)
    assert crop.y == 0.0


def test_t05_crop_pixels_match_tested_filter_graph():
    # The filter graph crops iw*0.51 x ih at x = iw*0.245: 980 x 1080 at 470.
    assert to_pixels(NormRect(0.245, 0, 0.51, 1), 1920, 1080) == PixelRect(470, 0, 980, 1080)


def test_t05_stacked_destinations_are_730_and_1190_px():
    face = to_pixels(NormRect(0, 0, 1, 0.38), 1080, 1920)
    game = to_pixels(NormRect(0, 0.38, 1, 0.62), 1080, 1920)
    assert face == PixelRect(0, 0, 1080, 730)
    assert game == PixelRect(0, 730, 1080, 1190)
    assert face.y + face.h == game.y  # adjacent, no gap row


def test_cover_crop_taller_source_crops_top_and_bottom():
    crop = cover_crop(1080, 1920, 1920, 1080)
    assert crop.w == 1.0
    assert crop.h == pytest.approx((1080 / 1920) ** 2)
    assert crop.y == pytest.approx((1 - crop.h) / 2)


def test_cover_crop_same_aspect_is_full_frame():
    assert cover_crop(1920, 1080, 1280, 720) == NormRect(0.0, 0.0, 1.0, 1.0)


def test_round_even_ties_go_up():
    assert [round_even(v) for v in (0, 0.9, 1.0, 2.9, 3.0, 729.6)] == [0, 0, 2, 2, 4, 730]


def test_to_pixels_odd_frame_stays_even_and_inside():
    px = to_pixels(NormRect(0, 0, 1, 1), 1081, 607)
    assert px.w % 2 == 0 and px.h % 2 == 0
    assert px.x + px.w <= 1081 and px.y + px.h <= 607


def test_to_pixels_rejects_sub_two_pixel_rect():
    with pytest.raises(ValueError):
        to_pixels(NormRect(0.5, 0.5, 0.0001, 0.5), 1920, 1080)
