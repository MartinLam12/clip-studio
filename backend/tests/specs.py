"""Hand-written ClipSpecs for render tests, one per preset.

Layer rectangles follow docs/SPEC.md "Layout and visual style > Presets":
stacked face 0-730 px over gameplay 730-1920 px, talking-head one full-frame
cover crop, safe-fit-blur a blurred cover copy under a sharp contain strip.
"""

from __future__ import annotations

from app.schemas import ClipSpec

FULL = {"x": 0, "y": 0, "w": 1, "h": 1}

# Face box of the SPEC example (= facecam_layout.mp4's facecam before 30 s).
FACE_CROP = {"x": 0.776, "y": 0.704, "w": 0.208, "h": 0.278}
# Stacked gameplay cover crop (T05): 980x1080 centred in 1920x1080.
GAME_CROP = {"x": 0.245, "y": 0, "w": 0.51, "h": 1}
# Talking head: a 9:16 crop, 608x1080, centred.
HEAD_CROP = {"x": 0.341667, "y": 0, "w": 0.316667, "h": 1}

STACK_SEAM = 0.38  # 0.38 * 1920 = 729.6 -> 730 px


def preset_layers(preset: str, face_crop: dict | None = None) -> list[dict]:
    if preset == "stacked-facecam":
        return [
            {"id": "face", "source_crop": face_crop or FACE_CROP,
             "destination": {"x": 0, "y": 0, "w": 1, "h": STACK_SEAM}, "fit": "cover", "effect": "none"},
            {"id": "game", "source_crop": GAME_CROP,
             "destination": {"x": 0, "y": STACK_SEAM, "w": 1, "h": 1 - STACK_SEAM}, "fit": "cover", "effect": "none"},
        ]
    if preset == "talking-head":
        return [{"id": "head", "source_crop": face_crop or HEAD_CROP, "destination": FULL,
                 "fit": "cover", "effect": "none"}]
    if preset == "safe-fit-blur":
        return [
            {"id": "bg", "source_crop": FULL, "destination": FULL, "fit": "cover", "effect": "blur"},
            {"id": "fg", "source_crop": FULL, "destination": FULL, "fit": "contain", "effect": "none"},
        ]
    raise ValueError(preset)


def make_spec(
    preset: str,
    segments: list[tuple[int, int]],
    *,
    offset_ms: int = 0,
    duration_ms: int = 10_000,
    layers: list[dict] | None = None,
    hook: str | None = None,
    normalize: bool = True,
    words: list[dict] | None = None,
    font_sha256: str = "b" * 64,
    caption_y: float = 0.40,
    hook_y: float = 0.07,
    highlight: bool | None = None,  # None: leave highlight_words out, as specs before W2-A2 did
) -> ClipSpec:
    length = sum(b - a for a, b in segments)
    data = {
        "schema_version": 1,
        "clip_id": "clp_test",
        "revision": 1,
        "source": {
            "vod_id": "vod_test", "asset_id": "asset_src", "sha256": "a" * 64,
            "offset_ms": offset_ms, "duration_ms": duration_ms,
            "canonical_width": 1920, "canonical_height": 1080,
        },
        "preset": {"id": preset, "version": 1},
        "output": {"width": 1080, "height": 1920, "fps": 30, "video_codec": "h264", "audio_codec": "aac",
                   "target_lufs": -14},
        "segments": [{"id": f"seg_{i:02d}", "source_in_ms": a, "source_out_ms": b}
                     for i, (a, b) in enumerate(segments)],
        "layers": layers if layers is not None else preset_layers(preset),
        "captions": {
            "style": {"font_asset_id": "font_01", "font_sha256": font_sha256, "font_size_px": 64,
                      "color": "#FFFFFF", "highlight_color": "#FFE14D", "outline_px": 4, "anchor_x": 0.5,
                      "anchor_y": caption_y, "max_words": 3},
            "words": words or [],
        },
        "overlays": [] if hook is None else [
            {"id": "hook", "kind": "hook", "text": hook, "start_ms": 0, "end_ms": length,
             "anchor_x": 0.5, "anchor_y": hook_y, "font_size_px": 58}
        ],
        "audio": {"source_gain_db": 0.0, "normalize": normalize},
        "meta": {"title": "", "description": "", "hashtags": [], "credit": "Test"},
    }
    if highlight is not None:
        data["captions"]["style"]["highlight_words"] = highlight
    return ClipSpec.model_validate(data)


def with_source_gain(spec: ClipSpec, gain_db: float) -> ClipSpec:
    """A copy of a (frozen) spec with ``audio.source_gain_db`` set, validated again."""
    data = spec.model_dump(mode="json")
    data["audio"]["source_gain_db"] = gain_db
    return ClipSpec.model_validate(data)
