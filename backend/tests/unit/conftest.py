import copy

import pytest

# The "Example (stacked facecam with hook)" spec from docs/SPEC.md, with
# placeholder hashes expanded to full length.
EXAMPLE_SPEC = {
    "schema_version": 1,
    "clip_id": "clp_8f2c",
    "revision": 1,
    "source": {
        "vod_id": "vod_7a1e",
        "asset_id": "asset_original_01",
        "sha256": "a" * 64,
        "offset_ms": 0,
        "duration_ms": 14400000,
        "canonical_width": 1920,
        "canonical_height": 1080,
    },
    "preset": {"id": "stacked-facecam", "version": 1},
    "output": {"width": 1080, "height": 1920, "fps": 30, "video_codec": "h264", "audio_codec": "aac", "target_lufs": -14},
    "segments": [{"id": "seg_01", "source_in_ms": 8101200, "source_out_ms": 8131000}],
    "layers": [
        {
            "id": "face",
            "source_crop": {"x": 0.776, "y": 0.704, "w": 0.208, "h": 0.278},
            "destination": {"x": 0, "y": 0, "w": 1, "h": 0.38},
            "fit": "cover",
            "effect": "none",
        },
        {
            "id": "game",
            "source_crop": {"x": 0.245, "y": 0, "w": 0.51, "h": 1},
            "destination": {"x": 0, "y": 0.38, "w": 1, "h": 0.62},
            "fit": "cover",
            "effect": "none",
        },
    ],
    "captions": {
        "style": {
            "font_asset_id": "font_01",
            "font_sha256": "b" * 64,
            "font_size_px": 64,
            "color": "#FFFFFF",
            "highlight_color": "#FFE14D",
            "outline_px": 4,
            "anchor_x": 0.5,
            "anchor_y": 0.40,
            "max_words": 3,
        },
        "words": [
            {"segment_id": "seg_01", "start_offset_ms": 120, "end_offset_ms": 600, "text": "WAIT"},
            {"segment_id": "seg_01", "start_offset_ms": 600, "end_offset_ms": 1210, "text": "he"},
        ],
    },
    "overlays": [
        {
            "id": "hook",
            "kind": "hook",
            "text": "He did NOT see that coming",
            "start_ms": 0,
            "end_ms": 29800,
            "anchor_x": 0.5,
            "anchor_y": 0.07,
            "font_size_px": 58,
        }
    ],
    "audio": {"source_gain_db": 0, "normalize": True},
    "meta": {"title": "", "description": "", "hashtags": [], "credit": "Creator name"},
}


@pytest.fixture
def spec() -> dict:
    """A fresh, valid ClipSpec dict that each test may mutate."""
    return copy.deepcopy(EXAMPLE_SPEC)
