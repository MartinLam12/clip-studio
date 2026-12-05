// Normalized rectangles (0–1 of the source frame) for the layout setup page.
// Mirrors backend/app/schemas.py Rect: x + w <= 1, y + h <= 1, non-zero area.

export type Rect = { x: number; y: number; w: number; h: number };
export type Point = { x: number; y: number };
export type Corner = "nw" | "ne" | "sw" | "se";

/** Smallest box side, as a share of the frame (about 20 px on 1080p). */
export const MIN_SIDE = 0.02;

const clamp01 = (v: number) => Math.min(1, Math.max(0, v));

/** The box spanned by two drag points, kept inside the frame and at least MIN_SIDE wide and high. */
export function rectFromPoints(a: Point, b: Point): Rect {
  let x0 = clamp01(Math.min(a.x, b.x));
  let x1 = clamp01(Math.max(a.x, b.x));
  let y0 = clamp01(Math.min(a.y, b.y));
  let y1 = clamp01(Math.max(a.y, b.y));
  if (x1 - x0 < MIN_SIDE) [x0, x1] = grow(x0, x1);
  if (y1 - y0 < MIN_SIDE) [y0, y1] = grow(y0, y1);
  return { x: x0, y: y0, w: x1 - x0, h: y1 - y0 };
}

function grow(lo: number, hi: number): [number, number] {
  const start = Math.min(lo, 1 - MIN_SIDE);
  return [start, start + MIN_SIDE];
}

/** Move by (dx, dy), stopping at the frame edges. */
export function moveRect(r: Rect, dx: number, dy: number): Rect {
  return {
    ...r,
    x: Math.min(1 - r.w, Math.max(0, r.x + dx)),
    y: Math.min(1 - r.h, Math.max(0, r.y + dy)),
  };
}

/** Drag one corner to p; the opposite corner stays put. */
export function resizeRect(r: Rect, corner: Corner, p: Point): Rect {
  const fixed: Point = {
    x: corner.includes("w") ? r.x + r.w : r.x,
    y: corner.includes("n") ? r.y + r.h : r.y,
  };
  return rectFromPoints(fixed, p);
}

/** Round to 4 decimals for the API, still satisfying x + w <= 1 and y + h <= 1. */
export function toApiRect(r: Rect): Rect {
  const q = (v: number) => Math.round(v * 10_000) / 10_000;
  const x = q(clamp01(r.x));
  const y = q(clamp01(r.y));
  const w = Math.max(0.0001, Math.min(q(r.w), q(1 - x)));
  const h = Math.max(0.0001, Math.min(q(r.h), q(1 - y)));
  return { x, y, w, h };
}

/** Pixel box (source size) to a normalized rect, or null if it is empty or outside the frame. */
export function fromPixels(px: Rect, width: number, height: number): Rect | null {
  if (![px.x, px.y, px.w, px.h].every(Number.isFinite) || width <= 0 || height <= 0) return null;
  if (px.w <= 0 || px.h <= 0 || px.x < 0 || px.y < 0) return null;
  if (px.x + px.w > width || px.y + px.h > height) return null;
  return { x: px.x / width, y: px.y / height, w: px.w / width, h: px.h / height };
}

export function toPixels(r: Rect, width: number, height: number): Rect {
  return { x: Math.round(r.x * width), y: Math.round(r.y * height), w: Math.round(r.w * width), h: Math.round(r.h * height) };
}

/**
 * The part of `region` (pixels) that fills a dstW×dstH slot with `cover`: the
 * largest centred sub-box with the slot's aspect ratio (as the renderer crops).
 */
export function coverCrop(region: Rect, dstW: number, dstH: number): Rect {
  const target = dstW / dstH;
  if (region.w / region.h > target) {
    const w = region.h * target;
    return { x: region.x + (region.w - w) / 2, y: region.y, w, h: region.h };
  }
  const h = region.w / target;
  return { x: region.x, y: region.y + (region.h - h) / 2, w: region.w, h };
}

/** Which corner handle of r (if any) is within `tol` of p; tol is per axis, in normalized units. */
export function hitCorner(r: Rect, p: Point, tolX: number, tolY: number): Corner | null {
  const corners: [Corner, number, number][] = [
    ["se", r.x + r.w, r.y + r.h],
    ["nw", r.x, r.y],
    ["ne", r.x + r.w, r.y],
    ["sw", r.x, r.y + r.h],
  ];
  for (const [c, cx, cy] of corners) if (Math.abs(p.x - cx) <= tolX && Math.abs(p.y - cy) <= tolY) return c;
  return null;
}

export function contains(r: Rect, p: Point): boolean {
  return p.x >= r.x && p.x <= r.x + r.w && p.y >= r.y && p.y <= r.y + r.h;
}
