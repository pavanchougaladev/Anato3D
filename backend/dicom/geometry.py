"""Spatial geometry algorithm (TRD section 4).

Order slices by projecting ImagePositionPatient onto the image-plane normal
computed from the ImageOrientationPatient direction cosines. Filenames and
InstanceNumber are never used as the primary spatial ordering key
(validation fixture GEO-003).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

import numpy as np

# Numeric tolerances.
ORIENTATION_TOL = 1e-4  # cosine consistency between slices
DUPLICATE_POS_TOL_MM = 1e-3  # two positions closer than this are duplicates
NONUNIFORM_REL_TOL = 0.02  # spacing spread above 2% of the median is flagged
GAP_REL_TOL = 0.25  # a step >1.25x median spacing is a gap


class GeometryError(Exception):
    """Raised when a series cannot be reconstructed on a physical grid."""


@dataclass
class SliceGeometry:
    """Geometry of one single-frame image."""

    position: tuple[float, float, float]  # ImagePositionPatient (mm)
    orientation: tuple[float, float, float, float, float, float]  # IOP
    pixel_spacing: tuple[float, float]  # (row spacing, column spacing) mm
    rows: int
    columns: int


@dataclass
class PlaneAxes:
    """Row/column direction cosines and plane normal of one image plane."""

    row: np.ndarray  # 3, direction of image columns
    column: np.ndarray  # 3, direction of image rows
    normal: np.ndarray  # 3, row x column

    @classmethod
    def from_iop(cls, orientation: Sequence[float] | np.ndarray) -> "PlaneAxes":
        vals = np.asarray(orientation, dtype=float).reshape(-1)
        if vals.size != 6:
            raise GeometryError("ImageOrientationPatient must have 6 values")
        row = vals[:3]
        column = vals[3:]
        for name, vec in (("row", row), ("column", column)):
            norm = float(np.linalg.norm(vec))
            if norm < 1e-6:
                raise GeometryError(f"ImageOrientationPatient {name} vector is degenerate")
            vec = vec / norm
            if name == "row":
                row = vec
            else:
                column = vec
        normal = np.cross(row, column)
        n_norm = float(np.linalg.norm(normal))
        if n_norm < 1e-6:
            raise GeometryError("row and column direction cosines are parallel")
        normal = normal / n_norm
        return cls(row=row, column=column, normal=normal)


def orientations_compatible(
    ref: Sequence[float], other: Sequence[float], tol: float = ORIENTATION_TOL
) -> bool:
    """Two IOPs are compatible when all three axes agree within tol.

    Deliberately rejects mixed-orientation series (GEO-009) instead of
    merging them silently.
    """
    try:
        a = PlaneAxes.from_iop(ref)
        b = PlaneAxes.from_iop(other)
    except GeometryError:
        return False
    axes_a = (a.row, a.column, a.normal)
    axes_b = (b.row, b.column, b.normal)
    for va, vb in zip(axes_a, axes_b):
        if float(np.linalg.norm(va - vb)) > tol:
            return False
    return True


@dataclass
class SpacingAnalysis:
    """Distribution of centre-to-centre slice intervals along the normal."""

    median_spacing_mm: float
    min_spacing_mm: float
    max_spacing_mm: float
    uniform: bool
    steps_mm: list[float] = field(default_factory=list)


@dataclass
class OrderingResult:
    """Physical slice order plus the anomaly inventory for the QA report."""

    sorted_positions_mm: list[float]  # scalar projections along the normal
    order: list[int]  # indices into the input list, physical order
    duplicate_indices: list[list[int]] = field(default_factory=list)
    gap_after: list[int] = field(default_factory=list)  # index (in sorted order) before a gap
    reversed_input: bool = False


def project_positions(positions: np.ndarray, normal: np.ndarray) -> np.ndarray:
    """Scalar projection of each (N,3) position onto the plane normal."""
    pos = np.asarray(positions, dtype=float).reshape(-1, 3)
    return pos @ normal


def order_slices(positions: np.ndarray, normal: np.ndarray) -> OrderingResult:
    """Order slices by physical projection along the normal (GEO-002/003/005)."""
    pos = np.asarray(positions, dtype=float).reshape(-1, 3)
    projections = project_positions(pos, normal)
    order = [int(i) for i in np.argsort(projections, kind="stable")]
    sorted_proj = projections[order]

    duplicates: list[list[int]] = []
    seen: list[int] = []
    for i in range(1, len(sorted_proj)):
        if abs(sorted_proj[i] - sorted_proj[i - 1]) < DUPLICATE_POS_TOL_MM:
            if not seen or seen[-1] != i - 1:
                seen.append(i - 1)
            seen.append(i)
        elif seen:
            unique = sorted(set(seen))
            if len(unique) > 1:
                duplicates.append(unique)
            seen = []
    if seen:
        unique = sorted(set(seen))
        if len(unique) > 1:
            duplicates.append(unique)

    # Did the physical order reverse the input order entirely?
    reversed_input = order == list(range(len(order)))[::-1] and len(order) > 1

    return OrderingResult(
        sorted_positions_mm=[float(v) for v in sorted_proj],
        order=order,
        duplicate_indices=duplicates,
        reversed_input=reversed_input,
    )


def analyze_spacing(sorted_proj: Sequence[float]) -> SpacingAnalysis:
    """Analyse centre-to-centre intervals of physically ordered slices."""
    proj = np.asarray(sorted_proj, dtype=float)
    if proj.size < 2:
        return SpacingAnalysis(
            median_spacing_mm=0.0,
            min_spacing_mm=0.0,
            max_spacing_mm=0.0,
            uniform=True,
            steps_mm=[],
        )
    steps = np.diff(proj)
    median = float(np.median(steps))
    if median <= 0:
        raise GeometryError("degenerate slice spacing (non-positive median interval)")
    rel_spread = float(np.max(np.abs(steps - median))) / median
    return SpacingAnalysis(
        median_spacing_mm=median,
        min_spacing_mm=float(np.min(steps)),
        max_spacing_mm=float(np.max(steps)),
        uniform=rel_spread <= NONUNIFORM_REL_TOL,
        steps_mm=[float(s) for s in steps],
    )


def detect_gaps(analysis: SpacingAnalysis) -> list[int]:
    """Indices in sorted order whose forward step exceeds (1+tol) x median."""
    if analysis.median_spacing_mm <= 0:
        return []
    threshold = analysis.median_spacing_mm * (1.0 + GAP_REL_TOL)
    return [i for i, step in enumerate(analysis.steps_mm) if step > threshold]


def volume_geometry(
    origin: Sequence[float], axes: PlaneAxes, spacing: Sequence[float]
) -> dict:
    """Explicit volume geometry descriptor (TRD section 5 / doc 05 section 6).

    Coordinate convention: DICOM LPS patient coordinates in millimetres.
    world = origin + direction @ diag(spacing) @ (i, j, k)
    where i = column index, j = row index, k = slice index.
    """
    direction = np.column_stack([axes.row, axes.column, axes.normal])
    return {
        "origin_xyz_mm": [float(v) for v in np.asarray(origin, dtype=float).reshape(3)],
        "spacing_xyz_mm": [float(v) for v in np.asarray(spacing, dtype=float).reshape(3)],
        "direction_matrix": [[float(v) for v in row] for row in direction],
        "coordinate_convention": "DICOM LPS",
        "units": "mm",
        "index_order": "(i, j, k) = (column, row, slice)",
    }


def voxel_to_world(geometry: dict, ijk: Sequence[float]) -> list[float]:
    """Map a voxel index triple to LPS millimetres using a volume descriptor."""
    origin = np.asarray(geometry["origin_xyz_mm"], dtype=float)
    spacing = np.asarray(geometry["spacing_xyz_mm"], dtype=float)
    direction = np.asarray(geometry["direction_matrix"], dtype=float)
    idx = np.asarray(ijk, dtype=float).reshape(3)
    return [float(v) for v in (origin + direction @ (spacing * idx))]
