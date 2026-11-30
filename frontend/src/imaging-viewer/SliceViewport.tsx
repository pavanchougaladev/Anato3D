import { useCallback, useEffect, useRef, useState } from "react";

export type Axis = "axial" | "coronal" | "sagittal";

export interface Crosshair {
  axial: { x: number; y: number }; // (i, j)
  coronal: { x: number; y: number }; // (i, k)
  sagittal: { x: number; y: number }; // (j, k)
}

export interface SliceGeometryInfo {
  shape: [number, number, number]; // (k, j, i)
  origin: number[]; // LPS mm
  spacing: number[]; // (x, y, z) mm
}

interface SliceViewportProps {
  axis: Axis;
  index: number;
  sliceUrl: string | null;
  overlayUrl?: string | null;
  crosshair: Crosshair;
  geometry: SliceGeometryInfo | null;
  label: string;
  onCrosshairMove: (axis: Axis, x: number, y: number) => void;
  onIndexChange?: (axis: Axis, index: number) => void;
  overlayOpacity?: number;
}

/**
 * One orthogonal viewport: draws the fetched PNG slice, optional mask
 * overlay, linked crosshair and the physical LPS coordinate under the
 * pointer (UI/UX brief sections 4-6).
 */
export default function SliceViewport({
  axis,
  index,
  sliceUrl,
  overlayUrl,
  crosshair,
  geometry,
  label,
  onCrosshairMove,
  onIndexChange,
  overlayOpacity = 0.45,
}: SliceViewportProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const baseImg = useRef<HTMLImageElement | null>(null);
  const overlayImg = useRef<HTMLImageElement | null>(null);
  const [coord, setCoord] = useState<string>("");

  // Axis-specific crosshair point for this view.
  const ch =
    axis === "axial"
      ? crosshair.axial
      : axis === "coronal"
        ? crosshair.coronal
        : crosshair.sagittal;

  const draw = useCallback(() => {
    const canvas = canvasRef.current;
    const img = baseImg.current;
    if (!canvas || !img) return;
    const rect = canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.max(1, Math.round(rect.width * dpr));
    canvas.height = Math.max(1, Math.round(rect.height * dpr));
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.fillStyle = "#171a20";
    ctx.fillRect(0, 0, canvas.width, canvas.height);

    // Fit the slice into the viewport preserving aspect ratio.
    const scale = Math.min(canvas.width / img.width, canvas.height / img.height);
    const w = img.width * scale;
    const h = img.height * scale;
    const x0 = (canvas.width - w) / 2;
    const y0 = (canvas.height - h) / 2;
    ctx.imageSmoothingEnabled = false;
    ctx.drawImage(img, x0, y0, w, h);

    const ov = overlayImg.current;
    if (ov) {
      ctx.globalAlpha = overlayOpacity;
      ctx.drawImage(ov, x0, y0, w, h);
      ctx.globalAlpha = 1;
    }

    // Crosshair over the drawn area.
    const cx = x0 + (ch.x / Math.max(img.width - 1, 1)) * w;
    const cy = y0 + (ch.y / Math.max(img.height - 1, 1)) * h;
    ctx.strokeStyle = "#147d83";
    ctx.lineWidth = Math.max(1, dpr);
    ctx.beginPath();
    ctx.moveTo(x0, cy);
    ctx.lineTo(x0 + w, cy);
    ctx.moveTo(cx, y0);
    ctx.lineTo(cx, y0 + h);
    ctx.stroke();
    ctx.strokeStyle = "rgba(255,255,255,0.6)";
    ctx.strokeRect(x0, y0, w, h);
  }, [ch.x, ch.y, overlayOpacity]);

  useEffect(() => {
    if (!sliceUrl) return;
    const img = new Image();
    img.onload = () => {
      baseImg.current = img;
      draw();
    };
    img.src = sliceUrl;
  }, [sliceUrl, draw]);

  useEffect(() => {
    if (!overlayUrl) {
      overlayImg.current = null;
      draw();
      return;
    }
    const img = new Image();
    img.onload = () => {
      overlayImg.current = img;
      draw();
    };
    img.src = overlayUrl;
  }, [overlayUrl, draw]);

  useEffect(() => {
    draw();
    const onResize = () => draw();
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [draw]);

  const toVoxel = (event: React.MouseEvent<HTMLCanvasElement>) => {
    const canvas = canvasRef.current;
    const img = baseImg.current;
    if (!canvas || !img) return null;
    const rect = canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const px = (event.clientX - rect.left) * dpr;
    const py = (event.clientY - rect.top) * dpr;
    const scale = Math.min(canvas.width / img.width, canvas.height / img.height);
    const w = img.width * scale;
    const h = img.height * scale;
    const x0 = (canvas.width - w) / 2;
    const y0 = (canvas.height - h) / 2;
    const u = ((px - x0) / Math.max(w, 1)) * img.width;
    const v = ((py - y0) / Math.max(h, 1)) * img.height;
    return {
      x: Math.min(Math.max(u, 0), img.width - 1),
      y: Math.min(Math.max(v, 0), img.height - 1),
      u,
      v,
      width: img.width,
      height: img.height,
    };
  };

  const physicalLabel = (u: number, v: number, width: number, height: number) => {
    if (!geometry) return "";
    const [kSize, jSize, iSize] = geometry.shape;
    const [sx, sy, sz] = geometry.spacing;
    const [ox, oy, oz] = geometry.origin;
    const i = (u / Math.max(iSize - 1, 1)) * (iSize - 1);
    const j = (v / Math.max(jSize - 1, 1)) * (jSize - 1);
    void width;
    void height;
    let xyz: [number, number, number];
    if (axis === "axial") xyz = [ox + i * sx, oy + j * sy, oz + index * sz];
    else if (axis === "coronal") xyz = [ox + i * sx, oy + index * sy, oz + j * sz];
    else xyz = [ox + index * sx, oy + i * sy, oz + j * sz];
    void kSize;
    return `LPS ${xyz[0].toFixed(1)}, ${xyz[1].toFixed(1)}, ${xyz[2].toFixed(1)} mm`;
  };

  const handleClick = (event: React.MouseEvent<HTMLCanvasElement>) => {
    const hit = toVoxel(event);
    if (!hit) return;
    onCrosshairMove(axis, Math.round(hit.x), Math.round(hit.y));
  };

  const handleMove = (event: React.MouseEvent<HTMLCanvasElement>) => {
    const hit = toVoxel(event);
    if (!hit) return;
    setCoord(physicalLabel(hit.u, hit.v, hit.width, hit.height));
  };

  const handleWheel = (event: React.WheelEvent<HTMLCanvasElement>) => {
    if (!onIndexChange) return;
    event.preventDefault();
    const delta = event.deltaY > 0 ? 1 : -1;
    onIndexChange(axis, index + delta);
  };

  return (
    <div className="viewport" data-axis={axis}>
      <span className="label">
        {label} · {index}
      </span>
      <span className="pos">{coord}</span>
      <canvas
        ref={canvasRef}
        onClick={handleClick}
        onMouseMove={handleMove}
        onWheel={handleWheel}
        role="img"
        aria-label={`${axis} slice view, slice ${index}`}
      />
    </div>
  );
}
