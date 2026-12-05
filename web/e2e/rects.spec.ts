// Unit tests for the layout box helpers (no browser needed).
import { expect, test } from "@playwright/test";

import { contains, coverCrop, fromPixels, hitCorner, MIN_SIDE, moveRect, rectFromPoints, resizeRect, toApiRect } from "../lib/rects";

const close = (a: number, b: number) => expect(a).toBeCloseTo(b, 6);

test("rectFromPoints orders, clamps to the frame and keeps a minimum size", () => {
  const ordered = rectFromPoints({ x: 0.6, y: 0.8 }, { x: 0.2, y: 0.1 });
  close(ordered.x, 0.2);
  close(ordered.y, 0.1);
  close(ordered.w, 0.4);
  close(ordered.h, 0.7);
  const r = rectFromPoints({ x: -0.5, y: 0.5 }, { x: 1.4, y: 1.2 });
  expect(r).toEqual({ x: 0, y: 0.5, w: 1, h: 0.5 });
  const tiny = rectFromPoints({ x: 0.999, y: 0.3 }, { x: 0.999, y: 0.3 });
  close(tiny.w, MIN_SIDE);
  close(tiny.h, MIN_SIDE);
  expect(tiny.x + tiny.w).toBeLessThanOrEqual(1);
});

test("moveRect stops at the frame edges and keeps the size", () => {
  const r = { x: 0.7, y: 0.1, w: 0.2, h: 0.3 };
  expect(moveRect(r, 0.5, -0.5)).toEqual({ x: 0.8, y: 0, w: 0.2, h: 0.3 });
  const m = moveRect(r, -0.1, 0.2);
  close(m.x, 0.6);
  close(m.y, 0.3);
});

test("resizeRect keeps the opposite corner fixed and can flip", () => {
  const r = { x: 0.2, y: 0.2, w: 0.2, h: 0.2 };
  const se = resizeRect(r, "se", { x: 0.5, y: 0.6 });
  close(se.x, 0.2);
  close(se.w, 0.3);
  close(se.h, 0.4);
  const nw = resizeRect(r, "nw", { x: 0.1, y: 0.15 });
  close(nw.x + nw.w, 0.4);
  close(nw.y + nw.h, 0.4);
  close(nw.x, 0.1);
  // Dragging past the fixed corner flips the box instead of going negative.
  const flipped = resizeRect(r, "se", { x: 0.1, y: 0.1 });
  expect(flipped.w).toBeGreaterThan(0);
  close(flipped.x, 0.1);
});

test("toApiRect rounds without breaking x + w <= 1", () => {
  const r = toApiRect({ x: 0.33333333, y: 0.12345678, w: 0.66666667, h: 0.87654322 });
  expect(r.x + r.w).toBeLessThanOrEqual(1);
  expect(r.y + r.h).toBeLessThanOrEqual(1);
  expect(r).toEqual({ x: 0.3333, y: 0.1235, w: 0.6667, h: 0.8765 });
});

test("fromPixels rejects boxes outside the frame or empty", () => {
  expect(fromPixels({ x: 1490, y: 760, w: 400, h: 300 }, 1920, 1080)).toEqual({ x: 1490 / 1920, y: 760 / 1080, w: 400 / 1920, h: 300 / 1080 });
  expect(fromPixels({ x: 1600, y: 0, w: 400, h: 100 }, 1920, 1080)).toBeNull();
  expect(fromPixels({ x: 0, y: 0, w: 0, h: 100 }, 1920, 1080)).toBeNull();
  expect(fromPixels({ x: -1, y: 0, w: 10, h: 10 }, 1920, 1080)).toBeNull();
  expect(fromPixels({ x: NaN, y: 0, w: 10, h: 10 }, 1920, 1080)).toBeNull();
});

test("coverCrop matches the spec's stacked gameplay math (T05: w = 0.51 of 1920x1080)", () => {
  const crop = coverCrop({ x: 0, y: 0, w: 1920, h: 1080 }, 1080, 1190);
  expect(crop.w / 1920).toBeCloseTo(0.51, 2);
  close(crop.x, (1920 - crop.w) / 2);
  close(crop.h, 1080);
  const tall = coverCrop({ x: 100, y: 0, w: 400, h: 1000 }, 1080, 730);
  close(tall.w, 400);
  close(tall.h, (400 * 730) / 1080);
  close(tall.y, (1000 - tall.h) / 2);
});

test("hitCorner and contains", () => {
  const r = { x: 0.2, y: 0.2, w: 0.4, h: 0.4 };
  expect(hitCorner(r, { x: 0.61, y: 0.59 }, 0.02, 0.02)).toBe("se");
  expect(hitCorner(r, { x: 0.2, y: 0.6 }, 0.02, 0.02)).toBe("sw");
  expect(hitCorner(r, { x: 0.4, y: 0.4 }, 0.02, 0.02)).toBeNull();
  expect(contains(r, { x: 0.4, y: 0.4 })).toBe(true);
  expect(contains(r, { x: 0.7, y: 0.4 })).toBe(false);
});
