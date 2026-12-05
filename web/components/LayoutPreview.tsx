"use client";

// A rough 9:16 preview of a preset on one source frame, drawn the way the
// renderer composes it (docs/SPEC.md "Layout and visual style > Presets"):
// stacked = face 0–730 px over gameplay 730–1920 px, both cover; talking-head
// = face cover; safe fit = 1080×608 strip over a blurred, darkened fill.

import { useEffect, useRef } from "react";

import type { PresetId } from "@/lib/api";
import { coverCrop, toPixels, type Rect } from "@/lib/rects";

const W = 270; // 1080 / 4
const H = 480; // 1920 / 4
const FACE_H = (730 / 1920) * H;

type Props = {
  src: string;
  preset: PresetId;
  face: Rect | null;
  game: Rect | null;
};

export function LayoutPreview({ src, preset, face, game }: Props) {
  const canvas = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const img = new Image();
    let cancelled = false;
    img.onload = () => {
      if (cancelled || !canvas.current) return;
      const ctx = canvas.current.getContext("2d");
      if (!ctx) return;
      const sw = img.naturalWidth;
      const sh = img.naturalHeight;
      const full: Rect = { x: 0, y: 0, w: sw, h: sh };
      const draw = (region: Rect, dx: number, dy: number, dw: number, dh: number) => {
        const c = coverCrop(region, dw, dh);
        ctx.drawImage(img, c.x, c.y, c.w, c.h, dx, dy, dw, dh);
      };
      ctx.filter = "none";
      ctx.fillStyle = "#000";
      ctx.fillRect(0, 0, W, H);
      if (preset === "stacked-facecam" && face && game) {
        draw(toPixels(face, sw, sh), 0, 0, W, FACE_H);
        draw(toPixels(game, sw, sh), 0, FACE_H, W, H - FACE_H);
      } else if (preset === "talking-head" && face) {
        draw(toPixels(face, sw, sh), 0, 0, W, H);
      } else {
        ctx.filter = "blur(6px) brightness(0.9)";
        draw(full, -10, -10, W + 20, H + 20);
        ctx.filter = "none";
        const stripH = (W * sh) / sw;
        ctx.drawImage(img, 0, 0, sw, sh, 0, (H - stripH) / 2, W, stripH);
      }
    };
    img.src = src;
    return () => {
      cancelled = true;
    };
  }, [src, preset, face, game]);

  return <canvas ref={canvas} width={W} height={H} className="layout-preview" aria-label="9:16 preview" role="img" />;
}
