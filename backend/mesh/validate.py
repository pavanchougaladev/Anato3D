"""Mesh QA metrics (TRD section 7, MESH tests).

Reports vertex/face counts, degenerate faces, connected components, surface
area, enclosed volume and watertightness — every value with explicit mm/mm^2/
mm^3 units.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from backend.mesh.generate import Mesh


@dataclass
class MeshQA:
    """Quantitative mesh quality report."""

    vertex_count: int
    face_count: int
    degenerate_faces: int
    connected_components: int
    surface_area_mm2: float
    volume_mm3: float
    watertight: bool
    bounds_min_mm: list[float]
    bounds_max_mm: list[float]
    warnings: list[str]

    def to_dict(self) -> dict:
        return {
            "vertex_count": self.vertex_count,
            "face_count": self.face_count,
            "degenerate_faces": self.degenerate_faces,
            "connected_components": self.connected_components,
            "surface_area_mm2": self.surface_area_mm2,
            "volume_mm3": self.volume_mm3,
            "watertight": self.watertight,
            "bounds_min_mm": self.bounds_min_mm,
            "bounds_max_mm": self.bounds_max_mm,
            "units": {"area": "mm^2", "volume": "mm^3", "length": "mm"},
            "warnings": self.warnings,
        }


def triangle_areas(mesh: Mesh) -> np.ndarray:
    v = mesh.vertices[mesh.faces]  # (F, 3, 3)
    cross = np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0])
    return 0.5 * np.linalg.norm(cross, axis=1)


def enclosed_volume(mesh: Mesh) -> float:
    """Signed volume via the divergence theorem; absolute value returned."""
    v = mesh.vertices[mesh.faces]
    triple = np.einsum("ij,ij->i", v[:, 0], np.cross(v[:, 1], v[:, 2]))
    return float(abs(triple.sum()) / 6.0)


def count_components(mesh: Mesh) -> int:
    """Union-find over face adjacency through shared edges."""
    n = mesh.vertices.shape[0]
    parent = np.arange(n, dtype=np.int64)

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = int(parent[x])
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for a, b, c in mesh.faces:
        union(int(a), int(b))
        union(int(b), int(c))
    used = np.unique(mesh.faces.reshape(-1))
    roots = {find(int(v)) for v in used}
    return len(roots)


def is_watertight(mesh: Mesh) -> bool:
    """Every undirected edge must be shared by exactly two triangles."""
    edges: dict[tuple[int, int], int] = {}
    for a, b, c in mesh.faces:
        for u, w in ((a, b), (b, c), (c, a)):
            key = (int(u), int(w)) if u < w else (int(w), int(u))
            edges[key] = edges.get(key, 0) + 1
    return all(count == 2 for count in edges.values())


def compute_qa(mesh: Mesh) -> MeshQA:
    """Full mesh QA report (TRD section 7)."""
    areas = triangle_areas(mesh)
    degenerate = int(np.count_nonzero(areas < 1e-12))
    warnings: list[str] = []
    if degenerate:
        warnings.append(f"{degenerate} degenerate (zero-area) face(s) present")
    comps = count_components(mesh)
    if comps > 1:
        warnings.append(
            f"{comps} connected components detected; no components were deleted automatically"
        )
    watertight = is_watertight(mesh)
    if not watertight:
        warnings.append("mesh is not watertight; enclosed volume is approximate")
    v_min = mesh.vertices.min(axis=0) if len(mesh.vertices) else np.zeros(3)
    v_max = mesh.vertices.max(axis=0) if len(mesh.vertices) else np.zeros(3)
    return MeshQA(
        vertex_count=int(mesh.vertices.shape[0]),
        face_count=int(mesh.faces.shape[0]),
        degenerate_faces=degenerate,
        connected_components=comps,
        surface_area_mm2=float(areas.sum()),
        volume_mm3=enclosed_volume(mesh),
        watertight=watertight,
        bounds_min_mm=[float(v) for v in v_min],
        bounds_max_mm=[float(v) for v in v_max],
        warnings=warnings,
    )
