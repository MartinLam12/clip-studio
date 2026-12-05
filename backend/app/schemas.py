"""ClipSpec v1: the only input the renderer reads (docs/SPEC.md, "ClipSpec v1").

Frozen in Week 1. Every model is strict, rejects unknown fields and
non-finite numbers, and is immutable once validated. No field carries a path
or filter text; files are referenced by asset ID + SHA-256.

Cross-field checks are field validators reading earlier fields through
``info.data``, so errors carry a field location (e.g. ``("segments",)`` with
``segments[2].source_out_ms`` in the message) instead of an empty one.
Field order in each model therefore matters.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationInfo, field_validator

from app.timeline import FPS, TimelineEntry, TimelineError, build_timeline, total_frames

SCHEMA_VERSION = 1

OUTPUT_WIDTH = 1080
OUTPUT_HEIGHT = 1920
MIN_OUTPUT_FRAMES = 1 * FPS  # 1 s
MAX_OUTPUT_FRAMES = 90 * FPS  # 90 s
MAX_SEGMENTS = 16
MAX_LAYERS = 3
MAX_OVERLAYS = 2
MAX_OVERLAY_TEXT = 80
MAX_HOOK_TEXT = 40

# Tolerance for x + w <= 1 with values like 0.776 + 0.224.
_EPS = 1e-9


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False, frozen=True)


Id = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Color = Annotated[str, StringConstraints(pattern=r"^#[0-9A-Fa-f]{6}$")]
Ms = Annotated[int, Field(ge=0)]
Unit = Annotated[float, Field(ge=0.0, le=1.0)]
PositiveUnit = Annotated[float, Field(gt=0.0, le=1.0)]
FontPx = Annotated[int, Field(ge=8, le=300)]

PresetId = Literal["stacked-facecam", "talking-head", "safe-fit-blur"]
Fit = Literal["cover", "contain"]
Effect = Literal["none", "blur"]
OverlayKind = Literal["hook"]


def _exactly(value: int) -> object:
    # Literal[1] would also accept True and 1.0; a strict int pinned by
    # ge/le does not.
    return Field(ge=value, le=value)


def _duplicate_id(items: list, field: str) -> None:
    seen: dict[str, int] = {}
    for i, item in enumerate(items):
        if item.id in seen:
            raise ValueError(f"{field}[{i}].id: duplicate id {item.id!r} (first at {field}[{seen[item.id]}])")
        seen[item.id] = i


class Rect(_Strict):
    """Normalized rectangle; x + w <= 1, y + h <= 1, non-zero area."""

    x: Unit
    y: Unit
    w: PositiveUnit
    h: PositiveUnit

    @field_validator("w")
    @classmethod
    def _w_in_bounds(cls, w: float, info: ValidationInfo) -> float:
        x = info.data.get("x")
        if x is not None and x + w > 1.0 + _EPS:
            raise ValueError(f"x + w must be <= 1 (got {x} + {w})")
        return w

    @field_validator("h")
    @classmethod
    def _h_in_bounds(cls, h: float, info: ValidationInfo) -> float:
        y = info.data.get("y")
        if y is not None and y + h > 1.0 + _EPS:
            raise ValueError(f"y + h must be <= 1 (got {y} + {h})")
        return h


class Source(_Strict):
    vod_id: Id
    asset_id: Id
    sha256: Sha256
    # Start of the pinned file on the canonical VOD timeline: 0 for a full
    # download, the section start for a section download.
    offset_ms: Ms
    # Length of the pinned file (not the whole VOD).
    duration_ms: Annotated[int, Field(gt=0)]
    canonical_width: Annotated[int, Field(gt=0, le=16384)]
    canonical_height: Annotated[int, Field(gt=0, le=16384)]


class Preset(_Strict):
    id: PresetId
    version: Annotated[int, Field(ge=1)]


class Output(_Strict):
    width: Annotated[int, _exactly(OUTPUT_WIDTH)]
    height: Annotated[int, _exactly(OUTPUT_HEIGHT)]
    fps: Annotated[int, _exactly(FPS)]
    video_codec: Literal["h264"]
    audio_codec: Literal["aac"]
    target_lufs: Annotated[int, _exactly(-14)]


class Segment(_Strict):
    id: Id
    source_in_ms: Ms
    source_out_ms: Ms

    @field_validator("source_out_ms")
    @classmethod
    def _out_after_in(cls, out: int, info: ValidationInfo) -> int:
        in_ = info.data.get("source_in_ms")
        if in_ is not None and out <= in_:
            raise ValueError(f"source_out_ms must be > source_in_ms ({in_})")
        return out


class Layer(_Strict):
    id: Id
    source_crop: Rect
    destination: Rect
    fit: Fit
    effect: Effect


class CaptionStyle(_Strict):
    font_asset_id: Id
    font_sha256: Sha256
    font_size_px: FontPx
    color: Color
    highlight_color: Color
    outline_px: Annotated[int, Field(ge=0, le=32)]
    anchor_x: Unit
    anchor_y: Unit
    max_words: Annotated[int, Field(ge=1, le=3)]
    # Light the spoken word. Specs written before W2-A2 lack the field and keep it on.
    highlight_words: bool = True


class Word(_Strict):
    """A caption word; offsets are relative to its segment's start."""

    segment_id: Id
    start_offset_ms: Ms
    end_offset_ms: Ms
    text: Annotated[str, StringConstraints(min_length=1, max_length=100)]

    @field_validator("end_offset_ms")
    @classmethod
    def _end_after_start(cls, end: int, info: ValidationInfo) -> int:
        start = info.data.get("start_offset_ms")
        if start is not None and end <= start:
            raise ValueError(f"end_offset_ms must be > start_offset_ms ({start})")
        return end


class Captions(_Strict):
    style: CaptionStyle
    words: Annotated[list[Word], Field(max_length=10_000)]


class Overlay(_Strict):
    """A text layer in output time (ms from the clip's first frame)."""

    id: Id
    kind: OverlayKind
    text: Annotated[str, StringConstraints(min_length=1, max_length=MAX_OVERLAY_TEXT)]
    start_ms: Ms
    end_ms: Ms
    anchor_x: Unit
    anchor_y: Unit
    font_size_px: FontPx

    @field_validator("text")
    @classmethod
    def _hook_length(cls, text: str, info: ValidationInfo) -> str:
        if info.data.get("kind") == "hook" and len(text) > MAX_HOOK_TEXT:
            raise ValueError(f"hook text must be at most {MAX_HOOK_TEXT} characters (got {len(text)})")
        return text

    @field_validator("end_ms")
    @classmethod
    def _end_after_start(cls, end: int, info: ValidationInfo) -> int:
        start = info.data.get("start_ms")
        if start is not None and end <= start:
            raise ValueError(f"end_ms must be > start_ms ({start})")
        return end


class Audio(_Strict):
    source_gain_db: Annotated[float, Field(ge=-30.0, le=30.0)]
    normalize: bool


class Meta(_Strict):
    title: Annotated[str, StringConstraints(max_length=200)]
    description: Annotated[str, StringConstraints(max_length=5000)]
    hashtags: Annotated[list[Annotated[str, StringConstraints(min_length=1, max_length=100)]], Field(max_length=30)]
    credit: Annotated[str, StringConstraints(max_length=200)]


class ClipSpec(_Strict):
    schema_version: int
    clip_id: Id
    revision: Annotated[int, Field(ge=1)]
    source: Source
    preset: Preset
    output: Output
    segments: Annotated[list[Segment], Field(min_length=1, max_length=MAX_SEGMENTS)]
    layers: Annotated[list[Layer], Field(min_length=1, max_length=MAX_LAYERS)]
    captions: Captions
    overlays: Annotated[list[Overlay], Field(max_length=MAX_OVERLAYS)]
    audio: Audio
    meta: Meta

    @field_validator("schema_version")
    @classmethod
    def _known_version(cls, v: int) -> int:
        if v != SCHEMA_VERSION:
            raise ValueError(f"unknown schema_version {v}; this server reads {SCHEMA_VERSION}")
        return v

    @field_validator("segments")
    @classmethod
    def _segments_valid(cls, segments: list[Segment], info: ValidationInfo) -> list[Segment]:
        _duplicate_id(segments, "segments")

        source: Source | None = info.data.get("source")
        if source is not None:
            lo, hi = source.offset_ms, source.offset_ms + source.duration_ms
            for i, seg in enumerate(segments):
                if seg.source_in_ms < lo:
                    raise ValueError(f"segments[{i}].source_in_ms {seg.source_in_ms} is before the source start {lo}")
                if seg.source_out_ms > hi:
                    raise ValueError(f"segments[{i}].source_out_ms {seg.source_out_ms} is past the source end {hi}")

        by_start = sorted(range(len(segments)), key=lambda i: segments[i].source_in_ms)
        for a, b in zip(by_start, by_start[1:]):
            if segments[b].source_in_ms < segments[a].source_out_ms:
                raise ValueError(f"segments[{b}] overlaps segments[{a}] in source time")

        try:
            timeline = build_timeline(segments)
        except TimelineError as e:
            raise ValueError(str(e)) from None
        frames = total_frames(timeline)
        if not MIN_OUTPUT_FRAMES <= frames <= MAX_OUTPUT_FRAMES:
            raise ValueError(f"output length is {frames} frames; must be {MIN_OUTPUT_FRAMES}-{MAX_OUTPUT_FRAMES} (1-90 s)")
        return segments

    @field_validator("layers")
    @classmethod
    def _layers_valid(cls, layers: list[Layer]) -> list[Layer]:
        _duplicate_id(layers, "layers")
        return layers

    @field_validator("captions")
    @classmethod
    def _captions_valid(cls, captions: Captions, info: ValidationInfo) -> Captions:
        segments: list[Segment] | None = info.data.get("segments")
        if segments is None:
            return captions
        lengths = {s.id: s.source_out_ms - s.source_in_ms for s in segments}
        for i, word in enumerate(captions.words):
            if word.segment_id not in lengths:
                raise ValueError(f"words[{i}].segment_id: unknown segment {word.segment_id!r}")
            if word.end_offset_ms > lengths[word.segment_id]:
                raise ValueError(
                    f"words[{i}].end_offset_ms {word.end_offset_ms} is past the end of "
                    f"segment {word.segment_id!r} ({lengths[word.segment_id]} ms)"
                )
        return captions

    @field_validator("overlays")
    @classmethod
    def _overlays_valid(cls, overlays: list[Overlay], info: ValidationInfo) -> list[Overlay]:
        _duplicate_id(overlays, "overlays")
        segments: list[Segment] | None = info.data.get("segments")
        if segments is None:
            return overlays
        length_ms = sum(s.source_out_ms - s.source_in_ms for s in segments)
        for i, ov in enumerate(overlays):
            if ov.end_ms > length_ms:
                raise ValueError(f"overlays[{i}].end_ms {ov.end_ms} is past the clip end ({length_ms} ms)")
        return overlays

    def timeline(self) -> tuple[TimelineEntry, ...]:
        return build_timeline(self.segments)
