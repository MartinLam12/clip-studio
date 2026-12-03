"""Crop and placement math shared by layout decisions and the renderer.

Rectangles are normalized to [0, 1] of the display frame (rotation and SAR
already applied). Pixel conversion rounds each *edge* to an even pixel, so
adjacent rectangles stay adjacent and every size is even for yuv420p.
"""

from __future__ import annotations

import math
from typing import NamedTuple


class NormRect(NamedTuple):
    x: float
    y: float
    w: float
    h: float


class PixelRect(NamedTuple):
    x: int
    y: int
    w: int
    h: int


def cover_crop(src_w: int, src_h: int, dst_w: int, dst_h: int) -> NormRect:
    """Largest centred source region with the destination's aspect ratio."""
    if min(src_w, src_h, dst_w, dst_h) <= 0:
        raise ValueError("dimensions must be positive")
    src_aspect = src_w / src_h
    dst_aspect = dst_w / dst_h
    if src_aspect > dst_aspect:  # source is wider: crop the sides
        w, h = dst_aspect / src_aspect, 1.0
    else:  # source is taller: crop top and bottom
        w, h = 1.0, src_aspect / dst_aspect
    return NormRect(x=(1.0 - w) / 2, y=(1.0 - h) / 2, w=w, h=h)


def round_even(value: float) -> int:
    """Nearest even integer, ties rounded up (away from banker's rounding)."""
    return 2 * math.floor(value / 2 + 0.5)


def to_pixels(rect: NormRect, width: int, height: int) -> PixelRect:
    """Convert a normalized rect to even-pixel coordinates inside the frame."""
    if width <= 0 or height <= 0:
        raise ValueError("frame dimensions must be positive")
    x0 = min(max(round_even(rect.x * width), 0), width)
    y0 = min(max(round_even(rect.y * height), 0), height)
    x1 = min(max(round_even((rect.x + rect.w) * width), 0), width)
    y1 = min(max(round_even((rect.y + rect.h) * height), 0), height)
    # An odd frame size can leave an odd far edge after clamping; trim it.
    x1 -= (x1 - x0) % 2
    y1 -= (y1 - y0) % 2
    if x1 - x0 < 2 or y1 - y0 < 2:
        raise ValueError(f"rect {rect} is smaller than 2 px in a {width}x{height} frame")
    return PixelRect(x=x0, y=y0, w=x1 - x0, h=y1 - y0)
