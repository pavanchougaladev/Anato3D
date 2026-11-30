"""Explicit resampling with recorded target grid and transform (TRD section 5).

Intensity volumes use linear interpolation; label masks use nearest-neighbour
(validation fixture GEO-012).
"""

from __future__ import annotations

from typing import Sequence

import numpy as np
from scipy import ndimage


class ResampleError(Exception):
    pass


def _affine_parameters(
    src_geometry: dict, target_geometry: dict
) -> tuple[np.ndarray, np.ndarray]:
    """Offset/matrix mapping target voxel indices to source voxel indices."""
    src_origin = np.asarray(src_geometry["origin_xyz_mm"], dtype=float)
    src_spacing = np.asarray(src_geometry["spacing_xyz_mm"], dtype=float)
    src_dir = np.asarray(src_geometry["direction_matrix"], dtype=float)
    tgt_origin = np.asarray(target_geometry["origin_xyz_mm"], dtype=float)
    tgt_spacing = np.asarray(target_geometry["spacing_xyz_mm"], dtype=float)
    tgt_dir = np.asarray(target_geometry["direction_matrix"], dtype=float)

    # world = O_s + D_s S_s i_s  =>  i_s = (D_s S_s)^-1 (O_t + D_t S_t i_t)
    matrix = np.linalg.solve(src_dir * src_spacing, tgt_dir * tgt_spacing)
    offset = np.linalg.solve(src_dir * src_spacing, tgt_origin - src_origin)
    return matrix, offset


def make_target_grid(
    geometry: dict,
    target_spacing_xyz_mm: Sequence[float],
    *,
    source_shape_ksji: Sequence[int] | None = None,
) -> tuple[dict, tuple[int, int, int]]:
    """Build a target geometry covering the same physical extent.

    The target keeps the source origin/direction and only changes spacing;
    the resulting shape covers the same physical extent along each axis.
    """
    tgt_spacing = np.asarray(target_spacing_xyz_mm, dtype=float).reshape(3)
    if np.any(tgt_spacing <= 0):
        raise ResampleError("target spacing must be positive")
    src_spacing = np.asarray(geometry["spacing_xyz_mm"], dtype=float)
    src_dir = np.asarray(geometry["direction_matrix"], dtype=float)
    src_origin = np.asarray(geometry["origin_xyz_mm"], dtype=float)

    new_geometry = {
        "origin_xyz_mm": [float(v) for v in src_origin],
        "spacing_xyz_mm": [float(v) for v in tgt_spacing],
        "direction_matrix": [[float(v) for v in row] for row in src_dir],
        "coordinate_convention": geometry.get("coordinate_convention", "DICOM LPS"),
        "units": "mm",
        "index_order": geometry.get("index_order", "(k, j, i) = (slice, row, column) for the data array"),
        "array_axis_order": "data[k, j, i]",
    }
    # Prefer an explicit source shape; fall back to the sidecar convention key.
    src_shape_raw = source_shape_ksji or geometry.get("shape_ksji")
    if src_shape_raw is not None:
        src_shape = np.asarray(src_shape_raw, dtype=float).reshape(3)
        # src_shape is (k, j, i); spacing is (x, y, z) -> reverse to match axes.
        shape = tuple(
            max(1, int(round(float(src_shape[i]) * float(src_spacing[2 - i]) / float(tgt_spacing[2 - i]))))
            for i in range(3)
        )
    else:
        shape = (1, 1, 1)
    return new_geometry, shape


def resample(
    data: np.ndarray,
    src_geometry: dict,
    target_geometry: dict,
    target_shape: Sequence[int],
    *,
    is_label: bool,
) -> tuple[np.ndarray, dict]:
    """Resample `data` (k, j, i) onto the target grid.

    Returns (resampled, record) where record documents the operation for the
    reproducibility sidecar.
    """
    if data.ndim != 3:
        raise ResampleError("expected a 3D array in (k, j, i) order")
    matrix, offset = _affine_parameters(src_geometry, target_geometry)
    order = 0 if is_label else 1
    mode = "nearest" if is_label else "constant"
    output = ndimage.affine_transform(
        data.astype(np.float32),
        matrix=matrix,
        offset=offset,
        output_shape=tuple(int(v) for v in target_shape),
        order=order,
        mode=mode,
        cval=0.0,
        prefilter=order > 1,
    )
    record = {
        "interpolation": "nearest-neighbour" if is_label else "trilinear",
        "source_geometry": src_geometry,
        "target_geometry": target_geometry,
        "target_shape_ksji": [int(v) for v in target_shape],
        "index_transform_target_to_source": {
            "matrix": [[float(v) for v in row] for row in matrix],
            "offset": [float(v) for v in offset],
        },
    }
    return output, record
