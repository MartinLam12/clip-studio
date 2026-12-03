"""Source -> output time mapping for ClipSpec segments.

All times are integer milliseconds. Source intervals are half-open
``[source_in_ms, source_out_ms)`` on the canonical VOD timeline; segments in
list order define output time. Frame boundaries are quantized from the
*cumulative* output time (round half up), never from each duration, so
rounding error never accumulates past half a frame.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

FPS = 30


class TimelineError(ValueError):
    """A segment list that cannot be mapped to output time."""


class ZeroFrameSegmentError(TimelineError):
    def __init__(self, segment_id: str) -> None:
        super().__init__(f"segment {segment_id!r} quantizes to zero frames")
        self.segment_id = segment_id


class SegmentLike(Protocol):
    @property
    def id(self) -> str: ...
    @property
    def source_in_ms(self) -> int: ...
    @property
    def source_out_ms(self) -> int: ...


@dataclass(frozen=True, slots=True)
class TimelineEntry:
    segment_id: str
    source_in_ms: int
    source_out_ms: int
    output_start_ms: int  # exact, before quantization
    output_end_ms: int
    start_frame: int  # quantized cumulative boundaries; the renderer cuts here
    end_frame: int

    @property
    def duration_ms(self) -> int:
        return self.source_out_ms - self.source_in_ms

    @property
    def frame_count(self) -> int:
        return self.end_frame - self.start_frame


def ms_to_frame(ms: int, fps: int = FPS) -> int:
    """Nearest frame boundary to ``ms``, rounding half up, in integer math."""
    if ms < 0:
        raise TimelineError(f"time must be >= 0, got {ms}")
    return (ms * fps + 500) // 1000


def build_timeline(segments: Sequence[SegmentLike], fps: int = FPS) -> tuple[TimelineEntry, ...]:
    entries: list[TimelineEntry] = []
    cursor_ms = 0
    for seg in segments:
        if seg.source_out_ms <= seg.source_in_ms:
            raise TimelineError(f"segment {seg.id!r}: source_out_ms must be > source_in_ms")
        start_ms = cursor_ms
        end_ms = cursor_ms + (seg.source_out_ms - seg.source_in_ms)
        start_frame = ms_to_frame(start_ms, fps)
        end_frame = ms_to_frame(end_ms, fps)
        if end_frame <= start_frame:
            raise ZeroFrameSegmentError(seg.id)
        entries.append(
            TimelineEntry(
                segment_id=seg.id,
                source_in_ms=seg.source_in_ms,
                source_out_ms=seg.source_out_ms,
                output_start_ms=start_ms,
                output_end_ms=end_ms,
                start_frame=start_frame,
                end_frame=end_frame,
            )
        )
        cursor_ms = end_ms
    return tuple(entries)


def total_frames(timeline: Sequence[TimelineEntry]) -> int:
    return timeline[-1].end_frame if timeline else 0


def source_to_output_ms(timeline: Sequence[TimelineEntry], source_ms: int) -> int | None:
    """Output time for a source time, or None if no segment contains it.

    Intervals are half-open, so a segment's out point is not part of it.
    """
    for entry in timeline:
        if entry.source_in_ms <= source_ms < entry.source_out_ms:
            return entry.output_start_ms + (source_ms - entry.source_in_ms)
    return None
