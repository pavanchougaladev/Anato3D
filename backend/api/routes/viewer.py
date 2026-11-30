"""Viewer data endpoints.

Serves windowed grayscale PNG slices for the orthogonal views and preview
mesh geometry for the 3D viewport, so the browser never needs to parse raw
medical formats.
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Literal

import numpy as np
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from PIL import Image

from backend.api.deps import DbSession, require_api_key
from backend.database.models import Mesh, Segmentation, Series
from backend.mesh.generate import Mesh as MeshGeometry
from backend.mesh.generate import decimate_mesh
from backend.reconstruction.volume_builder import load_volume
from backend.segmentation import mask_io

router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_api_key)])

# Modality-aware window/level presets (UI/UX brief section 6; CT presets are
# not applied blindly to MRI).
WINDOW_PRESETS: dict[str, dict[str, tuple[float, float]]] = {
    "CT": {
        "soft_tissue": (-100.0, 400.0),
        "lung": (-1350.0, -500.0),
        "bone": (-800.0, 2000.0),
        "abdomen": (150.0, 450.0),
        "full": (-1000.0, 1000.0),
    },
    "MR": {"default": (0.0, 1.0)},
}


def _apply_window(data: np.ndarray, window_center: float, window_width: float) -> np.ndarray:
    lo = window_center - window_width / 2.0
    hi = window_center + window_width / 2.0
    scaled = (np.clip(data, lo, hi) - lo) / max(hi - lo, 1e-6)
    return (scaled * 255.0).astype(np.uint8)


def _load_series_volume(session, series_id: str) -> tuple[np.ndarray, dict]:
    series = session.get(Series, series_id)
    if series is None:
        raise HTTPException(404, "series not found")
    if not series.volume_path:
        raise HTTPException(404, "series has no reconstructed volume yet")
    try:
        data, sidecar = load_volume(series.volume_path)
    except (FileNotFoundError, KeyError, OSError) as exc:
        raise HTTPException(409, f"volume unavailable: {exc}") from exc
    return data, sidecar


@router.get("/series/{series_id}/presets")
def series_presets(series_id: str, session: DbSession) -> dict:
    data, sidecar = _load_series_volume(session, series_id)
    modality = sidecar.get("modality", "CT")
    presets = WINDOW_PRESETS.get(modality, WINDOW_PRESETS["MR"])
    lo = float(np.percentile(data, 1))
    hi = float(np.percentile(data, 99))
    return {
        "modality": modality,
        "presets": [
            {"name": name, "window_center": (c + w) / 2.0, "window_width": w - c}
            for name, (c, w) in presets.items()
        ],
        "auto_window": {
            "window_center": (lo + hi) / 2.0,
            "window_width": max(hi - lo, 1e-6),
        },
        "value_units": sidecar.get("value_units", "arbitrary"),
        "shape_ksji": list(data.shape),
    }


@router.get("/series/{series_id}/slice")
def series_slice(
    series_id: str,
    session: DbSession,
    axis: Literal["axial", "coronal", "sagittal"] = "axial",
    index: int = 0,
    window_center: float | None = None,
    window_width: float | None = None,
) -> Response:
    """One orthogonal slice as PNG, windowed server-side."""
    data, sidecar = _load_series_volume(session, series_id)
    axis_map = {"axial": 0, "coronal": 1, "sagittal": 2}
    a = axis_map[axis]
    if not (0 <= index < data.shape[a]):
        raise HTTPException(
            422, f"index {index} out of range for {axis} (0..{data.shape[a] - 1})"
        )
    sl = [slice(None)] * 3
    sl[a] = index
    plane = data[tuple(sl)].astype(np.float32)
    if window_center is None or window_width is None:
        window_center = float(np.percentile(plane, 50)) if plane.size else 0.0
        window_width = float(np.percentile(plane, 99) - np.percentile(plane, 1)) or 1.0
    gray = _apply_window(plane, float(window_center), float(window_width))
    # Orient each plane consistently for display: axial as stored, coronal/
    # sagittal transposed so patient-right is left on screen.
    if axis == "coronal":
        gray = np.rot90(gray, 1)
    elif axis == "sagittal":
        gray = np.rot90(gray, 1)
    img = Image.fromarray(np.ascontiguousarray(gray), mode="L")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return Response(
        content=buf.getvalue(),
        media_type="image/png",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/segmentations/{segmentation_id}/overlay")
def segmentation_overlay(
    segmentation_id: str,
    session: DbSession,
    axis: Literal["axial", "coronal", "sagittal"] = "axial",
    index: int = 0,
) -> Response:
    """One mask slice as PNG (white on black) for the 2D overlay."""
    seg = session.get(Segmentation, segmentation_id)
    if seg is None:
        raise HTTPException(404, "segmentation not found")
    try:
        mask = mask_io.load_mask(seg.mask_path)
    except Exception as exc:
        raise HTTPException(409, f"mask unavailable: {exc}") from exc
    axis_map = {"axial": 0, "coronal": 1, "sagittal": 2}
    a = axis_map[axis]
    if not (0 <= index < mask.shape[a]):
        raise HTTPException(422, f"index {index} out of range for {axis}")
    sl = [slice(None)] * 3
    sl[a] = index
    plane = (mask[tuple(sl)] > 0).astype(np.uint8) * 255
    if axis in ("coronal", "sagittal"):
        plane = np.rot90(plane, 1)
    img = Image.fromarray(np.ascontiguousarray(plane), mode="L")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return Response(content=buf.getvalue(), media_type="image/png")


@router.get("/meshes/{mesh_id}/preview")
def mesh_preview(
    mesh_id: str,
    session: DbSession,
    max_vertices: int = 60000,
) -> dict:
    """Compact triangle soup for the browser 3D viewport.

    Returns LPS mm vertices centered on the mesh centroid plus the centroid
    itself so the UI can keep physical coordinates visible.
    """
    record = session.get(Mesh, mesh_id)
    if record is None:
        raise HTTPException(404, "mesh not found")
    # Always preview from the full-resolution export and simplify to the
    # requested budget here. The stored viewer_lod files are optional and may
    # be far coarser than the budget, which would show a blocky surface.
    path = Path(record.file_path)
    if not path.exists():
        raise HTTPException(410, "mesh file missing")
    vertices, faces = _read_stl(path) if path.suffix.lower() == ".stl" else _read_obj(path)
    decimated = False
    max_vertices = max(24, int(max_vertices))
    if vertices.shape[0] > max_vertices:
        # Vertex-cluster LOD: collapses vertices into a coherent surface instead
        # of dropping triangles, which leaves a shredded, "random" mesh.
        lod = decimate_mesh(
            MeshGeometry(vertices=vertices, faces=faces),
            target_reduction=1.0 - max_vertices / float(vertices.shape[0]),
        )
        vertices, faces = lod.vertices, lod.faces
        decimated = True
    centroid = vertices.mean(axis=0)
    return {
        "vertices_mm": np.round(vertices - centroid, 4).tolist(),
        "faces": faces.tolist(),
        "centroid_mm": centroid.tolist(),
        "vertex_count": int(vertices.shape[0]),
        "face_count": int(faces.shape[0]),
        "decimated": decimated,
        "units": "mm",
        "coordinate_convention": "DICOM LPS",
    }


def _read_stl(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Parse binary STL into vertices + triangle index faces."""
    raw = path.read_bytes()
    if len(raw) < 84:
        raise HTTPException(410, "STL file truncated")
    count = int(np.frombuffer(raw, dtype="<u4", count=1, offset=80)[0])
    expected = 84 + count * 50
    if len(raw) < expected:
        # Could be ASCII; fall back to a strict minimal parser.
        return _read_stl_ascii(raw.decode("ascii", "replace"))
    rec = np.frombuffer(raw, dtype=np.dtype([("n", "<3f4"), ("v", "<3f4", (3,)), ("attr", "<u2")]), count=count, offset=84)
    flat = rec["v"].reshape(-1, 3)  # (count * 3, 3) float32
    # Deduplicate shared corners by exact float32 bytes. Exporters write
    # identical coordinates for shared vertices, and a 1-D byte-key sort is
    # orders of magnitude faster than np.unique(axis=0) at this size.
    keys = np.ascontiguousarray(flat).view(np.dtype((np.void, flat.itemsize * 3))).ravel()
    _keys, first, inverse = np.unique(keys, return_index=True, return_inverse=True)
    vertices = flat[first].astype(np.float64)
    faces = inverse.reshape(-1, 3).astype(np.int64)
    return vertices, faces


def _read_stl_ascii(text: str) -> tuple[np.ndarray, np.ndarray]:
    verts: list[list[float]] = []
    faces: list[list[int]] = []
    current: list[list[float]] = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("vertex"):
            parts = line.split()
            current.append([float(parts[1]), float(parts[2]), float(parts[3])])
        elif line.startswith("endfacet"):
            if len(current) == 3:
                idx = []
                for v in current:
                    idx.append(len(verts))
                    verts.append(v)
                faces.append(idx)
            current = []
    if not verts:
        raise HTTPException(410, "no triangles found in STL file")
    return np.asarray(verts, dtype=np.float64), np.asarray(faces, dtype=np.int64)


def _read_obj(path: Path) -> tuple[np.ndarray, np.ndarray]:
    verts: list[list[float]] = []
    faces: list[list[int]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("v "):
            parts = line.split()
            verts.append([float(parts[1]), float(parts[2]), float(parts[3])])
        elif line.startswith("f "):
            idx = [int(p.split("/")[0]) - 1 for p in line.split()[1:4]]
            faces.append(idx)
    if not verts or not faces:
        raise HTTPException(410, "OBJ file has no geometry")
    return np.asarray(verts, dtype=np.float64), np.asarray(faces, dtype=np.int64)
