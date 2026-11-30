"""Unit-aware mesh export (TRD section 7).

Writes binary STL and OBJ in physical millimetres plus a JSON sidecar that
records units, coordinate convention, origin/reference, source segmentation
ID and processing settings.
"""

from __future__ import annotations

import struct
from pathlib import Path

import numpy as np

from backend.mesh.generate import Mesh
from backend.storage import write_json


def write_stl(mesh: Mesh, path: Path, *, solid_name: str = "anato3d_mesh") -> Path:
    """Binary STL export; vertices are already in physical mm (LPS)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    v = mesh.vertices[mesh.faces]  # (F, 3, 3)
    normals = np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0])
    norms = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = np.divide(normals, norms, out=np.zeros_like(normals), where=norms > 0)

    header = solid_name.encode("ascii", "replace")[:80].ljust(80, b"\0")
    with open(path, "wb") as fh:
        fh.write(header)
        fh.write(struct.pack("<I", int(mesh.faces.shape[0])))
        for tri, normal in zip(v, normals):
            fh.write(struct.pack("<3f", *normal))
            for vertex in tri:
                fh.write(struct.pack("<3f", *vertex))
            fh.write(struct.pack("<H", 0))
    return path


def write_obj(mesh: Mesh, path: Path) -> Path:
    """Wavefront OBJ export in millimetres."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = ["# Anato3D OBJ export", "# units: mm (DICOM LPS)"]
    for x, y, z in mesh.vertices:
        lines.append(f"v {x:.6f} {y:.6f} {z:.6f}")
    for a, b, c in mesh.faces + 1:  # OBJ indices are 1-based
        lines.append(f"f {a} {b} {c}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_sidecar(
    mesh: Mesh,
    path: Path,
    *,
    mesh_id: str,
    segmentation_id: str,
    source_mask_path: str,
    job_id: str,
    extra: dict | None = None,
) -> Path:
    """JSON sidecar with units, convention, lineage and processing settings."""
    payload = {
        "mesh_id": mesh_id,
        "segmentation_id": segmentation_id,
        "source_mask": source_mask_path,
        "job_id": job_id,
        "coordinate_convention": mesh.settings.get("coordinate_convention", "DICOM LPS"),
        "units": {"length": "mm", "area": "mm^2", "volume": "mm^3"},
        "origin_reference": "DICOM patient LPS coordinates preserved from source series",
        "processing": mesh.settings,
        "vertex_count": int(mesh.vertices.shape[0]),
        "face_count": int(mesh.faces.shape[0]),
        "safety_notice": "Research/education prototype; not for clinical use.",
    }
    if extra:
        payload.update(extra)
    write_json(Path(path), payload)
    return Path(path)


def export_mesh(
    mesh: Mesh,
    out_dir,
    *,
    mesh_id: str,
    segmentation_id: str,
    source_mask_path: str,
    job_id: str,
    formats: tuple[str, ...] = ("stl",),
) -> dict:
    """Export the mesh in the requested formats plus a sidecar; returns paths."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written: dict[str, str] = {}
    if "stl" in formats:
        p = write_stl(mesh, out / "model.stl", solid_name=f"anato3d_{mesh_id[:8]}")
        written["stl"] = str(p)
    if "obj" in formats:
        p = write_obj(mesh, out / "model.obj")
        written["obj"] = str(p)
    sidecar = write_sidecar(
        mesh,
        out / "metadata.json",
        mesh_id=mesh_id,
        segmentation_id=segmentation_id,
        source_mask_path=source_mask_path,
        job_id=job_id,
        extra={"formats": written},
    )
    written["sidecar"] = str(sidecar)
    return written
