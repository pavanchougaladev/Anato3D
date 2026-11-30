import { useEffect, useRef, useState } from "react";
import type { MeshPreview } from "../api/client";

interface MeshViewportProps {
  preview: MeshPreview | null;
  loading?: boolean;
}

interface Camera {
  rotX: number;
  rotY: number;
  zoom: number;
  panX: number;
  panY: number;
}

/**
 * Lightweight software-rendered 3D mesh viewport: painter's algorithm with
 * per-face flat shading. No WebGL dependency, deterministic and testable.
 * Rotation/zoom/pan respond to drag and wheel (brief section 6).
 */
export default function MeshViewport({ preview, loading }: MeshViewportProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const camera = useRef<Camera>({ rotX: -0.5, rotY: 0.6, zoom: 1.0, panX: 0, panY: 0 });
  const drag = useRef<{ x: number; y: number; button: number } | null>(null);
  const [rendered, setRendered] = useState(false);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;

    const draw = () => {
      const rect = canvas.getBoundingClientRect();
      const dpr = window.devicePixelRatio || 1;
      canvas.width = Math.max(1, Math.round(rect.width * dpr));
      canvas.height = Math.max(1, Math.round(rect.height * dpr));
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      ctx.setTransform(1, 0, 0, 1, 0, 0);
      ctx.fillStyle = "#171a20";
      ctx.fillRect(0, 0, canvas.width, canvas.height);

      if (!preview) {
        ctx.fillStyle = "#5b6b7c";
        ctx.font = `${13 * dpr}px sans-serif`;
        ctx.textAlign = "center";
        ctx.fillText(
          loading ? "Generating mesh…" : "No mesh yet — run mesh generation",
          canvas.width / 2,
          canvas.height / 2
        );
        setRendered(false);
        return;
      }

      const { rotX, rotY, zoom, panX, panY } = camera.current;
      const verts = preview.vertices_mm;
      const faces = preview.faces;
      const n = verts.length;

      // Rotation matrices (Y then X).
      const cosY = Math.cos(rotY);
      const sinY = Math.sin(rotY);
      const cosX = Math.cos(rotX);
      const sinX = Math.sin(rotX);

      const proj = new Float32Array(n * 2);
      const depth = new Float32Array(n);
      const cx = canvas.width / 2 + panX * dpr;
      const cy = canvas.height / 2 + panY * dpr;

      // Scale so the model fits: use its bounding radius.
      let radius = 1;
      for (let i = 0; i < n; i++) {
        const v = verts[i];
        const d = Math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]);
        if (d > radius) radius = d;
      }
      const baseScale = (Math.min(canvas.width, canvas.height) * 0.42 * zoom) / radius;

      for (let i = 0; i < n; i++) {
        const [x0, y0, z0] = verts[i];
        // Model space: LPS (x right, y up on screen via negation, z toward viewer).
        const x1 = x0 * cosY - z0 * sinY;
        const z1 = x0 * sinY + z0 * cosY;
        const y2 = y0 * cosX - z1 * sinX;
        const z2 = y0 * sinX + z1 * cosX;
        proj[i * 2] = cx + x1 * baseScale;
        proj[i * 2 + 1] = cy - y2 * baseScale;
        depth[i] = z2;
      }

      // Compute face normals + sort faces back-to-front.
      const order: number[] = [];
      const faceDepth: number[] = [];
      for (let f = 0; f < faces.length; f++) {
        const [a, b, c] = faces[f];
        order.push(f);
        faceDepth.push((depth[a] + depth[b] + depth[c]) / 3);
      }
      order.sort((ia, ib) => faceDepth[ia] - faceDepth[ib]);

      const light = [-0.4, 0.6, 0.7];
      const llen = Math.sqrt(light[0] ** 2 + light[1] ** 2 + light[2] ** 2);
      light[0] /= llen;
      light[1] /= llen;
      light[2] /= llen;

      for (const f of order) {
        const [ia, ib, ic] = faces[f];
        const a = verts[ia];
        const b = verts[ib];
        const c = verts[ic];
        // Normal in model space.
        const ux = b[0] - a[0];
        const uy = b[1] - a[1];
        const uz = b[2] - a[2];
        const vx = c[0] - a[0];
        const vy = c[1] - a[1];
        const vz = c[2] - a[2];
        let nx = uy * vz - uz * vy;
        let ny = uz * vx - ux * vz;
        let nz = ux * vy - uy * vx;
        const nl = Math.sqrt(nx * nx + ny * ny + nz * nz) || 1;
        nx /= nl;
        ny /= nl;
        nz /= nl;
        const diff = Math.abs(nx * light[0] + ny * light[1] + nz * light[2]);
        const shade = Math.round(70 + diff * 150);
        ctx.fillStyle = `rgb(${Math.round(shade * 0.55)}, ${Math.round(shade * 0.72)}, ${shade})`;
        ctx.beginPath();
        ctx.moveTo(proj[ia * 2], proj[ia * 2 + 1]);
        ctx.lineTo(proj[ib * 2], proj[ib * 2 + 1]);
        ctx.lineTo(proj[ic * 2], proj[ic * 2 + 1]);
        ctx.closePath();
        ctx.fill();
      }
      setRendered(true);
    };

    draw();
    const onResize = () => draw();
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [preview, loading]);

  const onMouseDown = (event: React.MouseEvent<HTMLCanvasElement>) => {
    drag.current = { x: event.clientX, y: event.clientY, button: event.button };
  };
  const onMouseUp = () => {
    drag.current = null;
  };
  const onMouseMove = (event: React.MouseEvent<HTMLCanvasElement>) => {
    if (!drag.current) return;
    const dx = event.clientX - drag.current.x;
    const dy = event.clientY - drag.current.y;
    drag.current.x = event.clientX;
    drag.current.y = event.clientY;
    const canvas = canvasRef.current;
    if (!canvas) return;
    if (drag.current.button === 2 || event.shiftKey) {
      camera.current.panX += dx;
      camera.current.panY += dy;
    } else {
      camera.current.rotY += dx * 0.01;
      camera.current.rotX += dy * 0.01;
    }
    // Re-trigger draw by dispatching a resize (cheap, no state churn).
    window.dispatchEvent(new Event("resize"));
  };
  const onWheel = (event: React.WheelEvent<HTMLCanvasElement>) => {
    event.preventDefault();
    camera.current.zoom *= event.deltaY > 0 ? 0.92 : 1.08;
    camera.current.zoom = Math.min(Math.max(camera.current.zoom, 0.1), 10);
    window.dispatchEvent(new Event("resize"));
  };

  return (
    <div className="viewport three-d">
      <span className="label">
        3D · {preview ? `${preview.vertex_count} V / ${preview.face_count} F` : "no mesh"}
        {preview?.decimated ? " · LOD preview" : ""}
      </span>
      <span className="pos">
        {preview ? `centroid LPS ${preview.centroid_mm.map((v) => v.toFixed(1)).join(", ")} mm` : ""}
      </span>
      <canvas
        ref={canvasRef}
        onMouseDown={onMouseDown}
        onMouseUp={onMouseUp}
        onMouseMove={onMouseMove}
        onWheel={onWheel}
        onContextMenu={(e) => e.preventDefault()}
        role="img"
        aria-label="3D mesh viewport, drag to rotate, shift-drag to pan, wheel to zoom"
        style={{ cursor: rendered ? "grab" : "default" }}
      />
    </div>
  );
}
