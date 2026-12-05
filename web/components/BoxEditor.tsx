"use client";

// One video frame with the face and gameplay boxes drawn over it. When
// editable: drag on empty space to draw the active box, drag inside a box to
// move it, drag a corner to resize it. Works with mouse, pen and touch.

import { useRef } from "react";

import { contains, hitCorner, moveRect, rectFromPoints, resizeRect, type Corner, type Point, type Rect } from "@/lib/rects";

export type BoxKind = "face" | "game";
export const BOX_LABEL: Record<BoxKind, string> = { face: "Face", game: "Gameplay" };

type Drag =
  | { mode: "draw"; kind: BoxKind; start: Point; moved: boolean }
  | { mode: "move"; kind: BoxKind; start: Point; orig: Rect }
  | { mode: "resize"; kind: BoxKind; corner: Corner; orig: Rect };

const HANDLE_PX = 14;

type Props = {
  src: string;
  alt: string;
  boxes: Record<BoxKind, Rect | null>;
  active: BoxKind;
  editable?: boolean;
  onChange?: (kind: BoxKind, rect: Rect) => void;
  onActivate?: (kind: BoxKind) => void;
};

export function BoxEditor({ src, alt, boxes, active, editable = false, onChange, onActivate }: Props) {
  const ref = useRef<HTMLDivElement>(null);
  const drag = useRef<Drag | null>(null);

  function point(e: React.PointerEvent): Point {
    const r = ref.current!.getBoundingClientRect();
    return { x: (e.clientX - r.left) / r.width, y: (e.clientY - r.top) / r.height };
  }

  function onPointerDown(e: React.PointerEvent<HTMLDivElement>) {
    if (!editable || e.button !== 0) return;
    const p = point(e);
    const r = ref.current!.getBoundingClientRect();
    const tolX = HANDLE_PX / r.width;
    const tolY = HANDLE_PX / r.height;
    // Only the active box shows handles, so only it can be resized; either
    // box can be moved, and the active one wins where they overlap.
    const order: BoxKind[] = active === "face" ? ["face", "game"] : ["game", "face"];
    let next: Drag | null = null;
    const activeBox = boxes[active];
    const corner = activeBox ? hitCorner(activeBox, p, tolX, tolY) : null;
    if (activeBox && corner) next = { mode: "resize", kind: active, corner, orig: activeBox };
    if (!next) {
      for (const kind of order) {
        const box = boxes[kind];
        if (box && contains(box, p)) {
          next = { mode: "move", kind, start: p, orig: box };
          break;
        }
      }
    }
    next ??= { mode: "draw", kind: active, start: p, moved: false };
    if (next.kind !== active) onActivate?.(next.kind);
    drag.current = next;
    e.currentTarget.setPointerCapture(e.pointerId);
    e.preventDefault();
  }

  function onPointerMove(e: React.PointerEvent<HTMLDivElement>) {
    const d = drag.current;
    if (!d || !onChange) return;
    const p = point(e);
    if (d.mode === "draw") {
      const r = ref.current!.getBoundingClientRect();
      // Ignore jitter so a plain click does not replace the box.
      if (!d.moved && Math.abs(p.x - d.start.x) * r.width < 4 && Math.abs(p.y - d.start.y) * r.height < 4) return;
      d.moved = true;
      onChange(d.kind, rectFromPoints(d.start, p));
    } else if (d.mode === "move") {
      onChange(d.kind, moveRect(d.orig, p.x - d.start.x, p.y - d.start.y));
    } else {
      onChange(d.kind, resizeRect(d.orig, d.corner, p));
    }
  }

  function onPointerUp(e: React.PointerEvent<HTMLDivElement>) {
    drag.current = null;
    if (e.currentTarget.hasPointerCapture(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId);
  }

  return (
    <div
      ref={ref}
      className={`box-frame${editable ? " editable" : ""}`}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerUp}
      data-testid={editable ? "box-editor" : undefined}
    >
      {/* eslint-disable-next-line @next/next/no-img-element -- a data: URL from the API */}
      <img src={src} alt={alt} draggable={false} />
      {(["game", "face"] as BoxKind[]).map((kind) => {
        const b = boxes[kind];
        if (!b) return null;
        return (
          <div
            key={kind}
            className={`box ${kind}${kind === active ? " active" : ""}`}
            style={{ left: `${b.x * 100}%`, top: `${b.y * 100}%`, width: `${b.w * 100}%`, height: `${b.h * 100}%` }}
            data-testid={editable ? `box-${kind}` : undefined}
          >
            <span className="box-label">{BOX_LABEL[kind]}</span>
            {editable && kind === active && (
              <>
                <i className="handle nw" />
                <i className="handle ne" />
                <i className="handle sw" />
                <i className="handle se" />
              </>
            )}
          </div>
        );
      })}
    </div>
  );
}
