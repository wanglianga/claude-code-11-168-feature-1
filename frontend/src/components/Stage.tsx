import { useEffect, useMemo, useRef, useState } from "react";
import type { Pointer } from "../types";

interface Props {
  imageUrl: string | null;
  width: number;
  height: number;
  pointer: Pointer | null;
  /** When false, pointer is intentionally NOT drawn (different deck/page). */
  pointerVisible: boolean;
  controllerMode?: boolean;
  onMove?: (x: number, y: number) => void;
  onLeave?: () => void;
  label?: string;
  overlay?: React.ReactNode;
}

/**
 * The "page canvas". The pointer is rendered ONLY when the incoming pointer's
 * deck+page equal the currently displayed deck+page; coordinates are normalized
 * and clamped to the visible area, so a left-bottom pointer on page 2 can never
 * be painted on page 30.
 */
export function Stage({
  imageUrl,
  width,
  height,
  pointer,
  pointerVisible,
  controllerMode,
  onMove,
  onLeave,
  label,
  overlay,
}: Props) {
  const boxRef = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });

  useEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => {
      setSize({ w: el.clientWidth, h: el.clientHeight });
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // Letterbox the page inside the available area preserving aspect ratio.
  const { left, top, w, h } = useMemo(() => {
    const ratio = width / height || 16 / 9;
    const availW = Math.max(1, size.w);
    const availH = Math.max(1, size.h);
    let pw = availW;
    let ph = availW / ratio;
    if (ph > availH) {
      ph = availH;
      pw = availH * ratio;
    }
    return { left: (availW - pw) / 2, top: (availH - ph) / 2, w: pw, h: ph };
  }, [size, width, height]);

  const handleMove = (ev: React.PointerEvent) => {
    if (!controllerMode || !onMove) return;
    const rect = (ev.currentTarget as HTMLElement).getBoundingClientRect();
    const x = Math.min(1, Math.max(0, (ev.clientX - rect.left) / rect.width));
    const y = Math.min(1, Math.max(0, (ev.clientY - rect.top) / rect.height));
    onMove(Number(x.toFixed(4)), Number(y.toFixed(4)));
  };

  return (
    <div className="stage" ref={boxRef}>
      <div
        className="stage-page"
        style={{ left, top, width: w, height: h }}
        onPointerMove={handleMove}
        onPointerLeave={() => controllerMode && onLeave?.()}
      >
        {imageUrl ? (
          <img
            className="stage-image"
            src={imageUrl}
            alt="资料页"
            draggable={false}
            style={{ width: w, height: h }}
          />
        ) : (
          <div className="stage-empty">
            <span className="dot-flashing" />
            <p>{label || "资料页尚未加载"}</p>
          </div>
        )}
        {pointerVisible && pointer && (
          <div
            className="pointer-dot"
            style={{ left: `${pointer.x * 100}%`, top: `${pointer.y * 100}%` }}
            title={`指针 ${(pointer.x * 100).toFixed(1)}% / ${(pointer.y * 100).toFixed(1)}%`}
          >
            <span className="pointer-ring" />
            <span className="pointer-core" />
          </div>
        )}
        {overlay}
      </div>
      {size.w > 0 && (
        <div className="stage-hint" aria-hidden>
          <span>
            画布 {width}×{height} · 可见区域 {(w / (size.w || 1) * 100).toFixed(0)}%
          </span>
        </div>
      )}
    </div>
  );
}
