"""Packager: candidate + layout + preset + words + hook -> ClipSpec revision 1.

docs/SPEC.md "Component contracts > Packager": same inputs give the same spec.
This module is pure: no database, no files, no clock. Every value comes from
an argument or from the preset table below (docs/SPEC.md "Layout and visual
style > Presets"), so the result is deterministic.

* ``stacked-facecam``: the profile's face box covers 0-730 px (0.38 of the
  height), its gameplay box covers 730-1920 px. Captions at y 0.40 (the seam),
  hook at y 0.07 (over the face).
* ``talking-head``: the face box covers the whole frame. Captions 0.70, hook 0.10.
* ``safe-fit-blur``: a blurred cover copy of the whole source under a sharp
  contain copy. Captions 0.70 (below the strip), hook 0.25 (above it).

Caption words come from :func:`app.caption_words.build_caption_words`; its
warning (no speech / ASR failed / partial) becomes a clip warning. A layout
fallback to safe fit is a warning too, with the layout decision's reason.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.caption_words import Transcript, build_caption_words
from app.layout import LayoutDecision
from app.schemas import SCHEMA_VERSION, ClipSpec, Rect, Segment

STACK_SEAM = 0.38  # 0.38 * 1920 = 729.6 -> 730 px
FULL = {"x": 0, "y": 0, "w": 1, "h": 1}
CAPTION_FONT_PX = 64
HOOK_FONT_PX = 58
PRESET_VERSION = 1
HIGHLIGHT_ENV = "CLIPSTUDIO_CAPTION_HIGHLIGHT"  # "0" turns the spoken-word highlight off; default on
SEGMENT_ID = "seg_01"

# preset -> (caption anchor_y, hook anchor_y)
ANCHORS = {
    "stacked-facecam": (0.40, 0.07),
    "talking-head": (0.70, 0.10),
    "safe-fit-blur": (0.70, 0.25),
}

LAYOUT_WARNING = "layout_safe_fit"


@dataclass(frozen=True, slots=True)
class PinnedSource:
    """A ready video asset the clip renders from (``source`` or ``section``)."""

    vod_id: str
    asset_id: str
    sha256: str
    offset_ms: int  # VOD time of the file's t = 0
    duration_ms: int  # length of the file
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class PinnedFont:
    asset_id: str
    sha256: str


@dataclass(frozen=True, slots=True)
class Packaged:
    spec: ClipSpec
    warnings: tuple[dict[str, str], ...]


def _rect(r: Rect | None) -> dict[str, float]:
    assert r is not None
    return r.model_dump()


def layers_for(decision: LayoutDecision) -> list[dict[str, Any]]:
    if decision.preset == "stacked-facecam":
        return [
            {"id": "face", "source_crop": _rect(decision.face_rect),
             "destination": {"x": 0, "y": 0, "w": 1, "h": STACK_SEAM}, "fit": "cover", "effect": "none"},
            {"id": "game", "source_crop": _rect(decision.game_rect),
             "destination": {"x": 0, "y": STACK_SEAM, "w": 1, "h": 1 - STACK_SEAM}, "fit": "cover",
             "effect": "none"},
        ]
    if decision.preset == "talking-head":
        return [{"id": "head", "source_crop": _rect(decision.face_rect), "destination": FULL,
                 "fit": "cover", "effect": "none"}]
    return [
        {"id": "bg", "source_crop": FULL, "destination": FULL, "fit": "cover", "effect": "blur"},
        {"id": "fg", "source_crop": FULL, "destination": FULL, "fit": "contain", "effect": "none"},
    ]


def highlight_setting(environ: Mapping[str, str] | None = None) -> bool:
    """Spoken-word highlight for new specs: on unless ``CLIPSTUDIO_CAPTION_HIGHLIGHT`` is 0/false/off/no.

    The W2-A2 timing check put whisper.cpp DTW word-start p90 at 326 ms (over
    the 300 ms rule), but the highlight was checked by eye on a real clip and
    turned on by default (docs/SPEC.md Decisions, ASR).
    """
    env = os.environ if environ is None else environ
    return env.get(HIGHLIGHT_ENV, "1").strip().lower() not in {"0", "false", "off", "no"}


def package(
    *,
    clip_id: str,
    source: PinnedSource,
    start_ms: int,
    end_ms: int,
    decision: LayoutDecision,
    transcript: Transcript,
    font: PinnedFont,
    hook_text: str | None = None,
    credit: str = "",
    highlight_words: bool = True,
) -> Packaged:
    """ClipSpec revision 1 for one interval. Raises ``pydantic.ValidationError`` if it is invalid."""
    segment = Segment(id=SEGMENT_ID, source_in_ms=start_ms, source_out_ms=end_ms)
    captions = build_caption_words([segment], transcript)
    caption_y, hook_y = ANCHORS[decision.preset]
    length = end_ms - start_ms
    hook = (hook_text or "").strip()
    data = {
        "schema_version": SCHEMA_VERSION,
        "clip_id": clip_id,
        "revision": 1,
        "source": {
            "vod_id": source.vod_id, "asset_id": source.asset_id, "sha256": source.sha256,
            "offset_ms": source.offset_ms, "duration_ms": source.duration_ms,
            "canonical_width": source.width, "canonical_height": source.height,
        },
        "preset": {"id": decision.preset, "version": PRESET_VERSION},
        "output": {"width": 1080, "height": 1920, "fps": 30, "video_codec": "h264", "audio_codec": "aac",
                   "target_lufs": -14},
        "segments": [segment.model_dump()],
        "layers": layers_for(decision),
        "captions": {
            "style": {"font_asset_id": font.asset_id, "font_sha256": font.sha256, "font_size_px": CAPTION_FONT_PX,
                      "color": "#FFFFFF", "highlight_color": "#FFE14D", "outline_px": 4,
                      "anchor_x": 0.5, "anchor_y": caption_y, "max_words": 3,
                      "highlight_words": highlight_words},
            "words": captions.word_dicts(),
        },
        "overlays": [] if not hook else [
            {"id": "hook", "kind": "hook", "text": hook, "start_ms": 0, "end_ms": length,
             "anchor_x": 0.5, "anchor_y": hook_y, "font_size_px": HOOK_FONT_PX},
        ],
        "audio": {"source_gain_db": 0.0, "normalize": True},
        "meta": {"title": "", "description": "", "hashtags": [], "credit": credit},
    }
    spec = ClipSpec.model_validate(data)
    warnings = [w.as_json() for w in captions.warnings]
    if decision.is_fallback:
        warnings.append({"code": LAYOUT_WARNING, "message": "Safe fit layout: " + decision.reason})
    return Packaged(spec=spec, warnings=tuple(warnings))
