"""Volume reconstruction with explicit origin, spacing, direction and units.

The original slice grid is the source of truth (TRD section 5); resampling to
a regular grid happens only on explicit request and is recorded in the
geometry sidecar.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import numpy as np

from backend.dicom.geometry import GeometryError, PlaneAxes, analyze_spacing, order_slices
from backend.dicom.metadata import ParsedInstance, read_pixels


@dataclass
class Volume:
    """An image volume in the DICOM LPS coordinate system."""

    data: np.ndarray  # (slices, rows, columns)
    geometry: dict  # origin/spacing/direction/convention/units (see geometry.volume_geometry)
    slice_positions_mm: list[float]  # physical scalar projection per slice
    modality: str
    value_units: str  # e.g. HU for CT after rescale


def build_volume(instances: list[ParsedInstance]) -> Volume:
    """Assemble a volume from one compatible series (FR-03/FR-05, GEO-001..005).

    Slices are ordered by physical projection onto the plane normal; filename
    and InstanceNumber order are ignored.
    """
    if not instances:
        raise GeometryError("cannot build a volume from an empty series")
    ref = instances[0]
    if ref.orientation is None or ref.position is None or ref.pixel_spacing is None:
        raise GeometryError("series lacks required geometry metadata")

    axes = PlaneAxes.from_iop(ref.orientation)
    positions = np.array([inst.position for inst in instances], dtype=float)
    ordering = order_slices(positions, axes.normal)
    ordered = [instances[i] for i in ordering.order]
    analysis = analyze_spacing(ordering.sorted_positions_mm)

    slices: list[np.ndarray] = []
    for inst in ordered:
        arr = read_pixels(inst)
        if arr.shape != (ref.rows, ref.columns):
            raise GeometryError(
                f"instance {inst.path.name} has shape {arr.shape}, expected {(ref.rows, ref.columns)}"
            )
        slices.append(arr)
    data = np.stack(slices, axis=0)

    spacing = (
        float(ref.pixel_spacing[1]),  # x: column spacing (i axis)
        float(ref.pixel_spacing[0]),  # y: row spacing (j axis)
        analysis.median_spacing_mm,  # z: slice interval (k axis)
    )
    first_position = np.asarray(ordered[0].position, dtype=float)
    geometry = _volume_geometry(first_position, axes, spacing)

    value_units = "HU" if ref.modality == "CT" else "arbitrary"
    return Volume(
        data=data,
        geometry=geometry,
        slice_positions_mm=ordering.sorted_positions_mm,
        modality=ref.modality,
        value_units=value_units,
    )


def _volume_geometry(origin: np.ndarray, axes: PlaneAxes, spacing: tuple[float, float, float]) -> dict:
    direction = np.column_stack([axes.row, axes.column, axes.normal])
    return {
        "origin_xyz_mm": [float(v) for v in origin],
        "spacing_xyz_mm": [float(v) for v in spacing],
        "direction_matrix": [[float(v) for v in row] for row in direction],
        "coordinate_convention": "DICOM LPS",
        "units": "mm",
        "index_order": "(k, j, i) = (slice, row, column) for the data array",
        "array_axis_order": "data[k, j, i]",
    }


def world_to_voxel(geometry: dict, world_xyz: Sequence[float]) -> list[float]:
    """Map LPS millimetres back to continuous voxel indices (round trip, FR-05)."""
    origin = np.asarray(geometry["origin_xyz_mm"], dtype=float)
    spacing = np.asarray(geometry["spacing_xyz_mm"], dtype=float)
    direction = np.asarray(geometry["direction_matrix"], dtype=float)
    delta = np.asarray(world_xyz, dtype=float) - origin
    # direction is orthonormal by construction; use its transpose as inverse.
    idx = (direction.T @ delta) / spacing
    return [float(v) for v in idx]


def save_volume(volume: Volume, out_dir) -> dict:
    """Persist volume data (npz) plus a JSON geometry sidecar; returns paths."""
    from pathlib import Path

    from backend.storage import write_json

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    data_path = out / "volume.npz"
    np.savez_compressed(
        data_path,
        data=volume.data.astype(np.float32),
        slice_positions=np.asarray(volume.slice_positions_mm, dtype=np.float64),
    )
    sidecar = {
        "shape_ksji": list(volume.data.shape),
        "geometry": volume.geometry,
        "modality": volume.modality,
        "value_units": volume.value_units,
        "slice_positions_mm": volume.slice_positions_mm,
        "data_file": data_path.name,
    }
    write_json(out / "geometry.json", sidecar)
    return {"data_path": data_path, "sidecar_path": out / "geometry.json"}


def load_volume(volume_dir) -> tuple[np.ndarray, dict]:
    """Load a saved volume and its sidecar."""
    from pathlib import Path

    from backend.storage import read_json

    out = Path(volume_dir)
    sidecar = read_json(out / "geometry.json")
    if sidecar is None:
        raise FileNotFoundError(f"no geometry sidecar in {out}")
    with np.load(out / sidecar["data_file"]) as loaded:
        return loaded["data"], sidecar
