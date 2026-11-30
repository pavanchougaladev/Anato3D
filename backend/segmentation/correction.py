"""Manual segmentation correction with revision preservation (FR-07, TRD section 6).

Editing a mask always creates a new revision; the original automated
prediction is never overwritten (flow section 6).
"""

from __future__ import annotations

import numpy as np
from scipy import ndimage


class EditError(Exception):
    pass


def apply_brush_strokes(
    mask: np.ndarray,
    strokes: list[dict],
) -> np.ndarray:
    """Apply brush/erase strokes to one slice of a 3D mask.

    Each stroke: {axis: 'axial'|'coronal'|'sagittal', index: int,
                  points: [[u, v], ...], radius_mm: float,
                  spacing_uv_mm: (float, float), value: 0|1}
    Coordinates (u, v) are voxel coordinates within the slice plane.
    """
    out = mask.copy()
    if out.ndim != 3:
        raise EditError("mask must be 3D")
    for stroke in strokes:
        axis = stroke.get("axis", "axial")
        index = int(stroke.get("index", -1))
        value = int(stroke.get("value", 1))
        if value not in (0, 1):
            raise EditError("stroke value must be 0 (erase) or 1 (paint)")
        spacing_uv = stroke.get("spacing_uv_mm", (1.0, 1.0))
        sy, sx = float(spacing_uv[0]), float(spacing_uv[1])
        radius_mm = float(stroke.get("radius_mm", 3.0))
        if radius_mm <= 0:
            raise EditError("brush radius must be positive")
        points = stroke.get("points") or []
        if not points:
            continue
        axis_map = {"axial": 0, "coronal": 1, "sagittal": 2}
        if axis not in axis_map:
            raise EditError(f"unknown axis {axis!r}")
        kji = list(out.shape)
        plane_axes = [a for a in range(3) if a != axis_map[axis]]
        if not (0 <= index < kji[axis_map[axis]]):
            raise EditError(f"slice index {index} out of range for {axis}")

        # Convert radius to voxels per in-plane axis, then test in mm space.
        radius_vox_u = radius_mm / sy
        radius_vox_v = radius_mm / sx
        radii_by_axis = {plane_axes[0]: radius_vox_u, plane_axes[1]: radius_vox_v}
        # Index with slices (not .take) so edits mutate the output array in place.
        sl = [slice(None)] * 3
        sl[axis_map[axis]] = index
        slice_view = out[tuple(sl)]
        for u, v in points:
            u_i, v_i = int(round(float(u))), int(round(float(v)))
            ru = int(np.ceil(radius_vox_u))
            rv = int(np.ceil(radius_vox_v))
            u0, u1 = max(0, u_i - ru), min(slice_view.shape[0], u_i + ru + 1)
            v0, v1 = max(0, v_i - rv), min(slice_view.shape[1], v_i + rv + 1)
            if u0 >= u1 or v0 >= v1:
                continue
            uu = np.arange(u0, u1)[:, None]
            vv = np.arange(v0, v1)[None, :]
            # Voxel offsets converted to millimetres before comparing to radius.
            du = (uu - u_i) * sy
            dv = (vv - v_i) * sx
            disk = (du**2 + dv**2) <= radius_mm**2
            target = slice_view[u0:u1, v0:v1]
            if value == 1:
                target[disk] = 1
            else:
                target[disk] = 0
    return out


def undo_strokes(
    mask_before: np.ndarray,
    strokes: list[dict],
) -> np.ndarray:
    """Client-side undo helper: nothing to recompute server-side.

    Revisions are stored server-side; this exists for API symmetry and tests.
    """
    return mask_before.copy()


def save_revision(
    mask: np.ndarray,
    *,
    previous_revisions: list[dict],
    label_name: str,
    method: str,
) -> dict:
    """Compute revision metadata for a newly saved mask revision."""
    next_revision = 0
    for rev in previous_revisions:
        next_revision = max(next_revision, int(rev.get("revision", 0)))
    next_revision += 1
    voxels = int(np.count_nonzero(mask))
    return {
        "revision": next_revision,
        "label_name": label_name,
        "method": method,
        "voxel_count": voxels,
        "derived_from": previous_revisions[-1].get("segmentation_id") if previous_revisions else None,
    }


def fill_holes_all_planes(mask: np.ndarray) -> np.ndarray:
    """Fill interior cavities in 3D and in every orthogonal 2D plane.

    A 3D :func:`scipy.ndimage.binary_fill_holes` only fills cavities that are
    fully enclosed in three dimensions. Air, fat or vessel pockets that reach
    the outside through a thin channel (normal in abdominal CT) survive as
    hundreds of small internal holes, so a threshold mask renders as a
    "spongy" blob and its mesh gains a matching set of internal surfaces.

    Filling each axial/coronal/sagittal plane as well seals those channels: a
    cavity is kept only when it is open in all three orientations (a true
    notch or lumen, not a one-voxel wide leak). Only background enclosed by
    foreground is added — no foreground voxel is ever removed.
    """
    out = np.asarray(mask, dtype=bool)
    out = ndimage.binary_fill_holes(out)
    for axis in range(out.ndim):
        planes = np.moveaxis(out, axis, 0)
        out = np.moveaxis(
            np.stack([ndimage.binary_fill_holes(plane) for plane in planes]),
            0,
            axis,
        )
    return out


def cleanup_mask(mask: np.ndarray, *, fill_holes: bool = True, min_voxels: int = 0) -> np.ndarray:
    """Conservative post-processing; never removes components by size alone."""
    out = mask.astype(bool)
    if fill_holes:
        out = fill_holes_all_planes(out)
    if min_voxels > 0:
        # Removal is opt-in and only applies to components below threshold;
        # default (0) keeps all components (TRD section 6 rationale).
        labels, count = ndimage.label(out)
        if count:
            sizes = ndimage.sum(out, labels, index=np.arange(1, count + 1))
            keep = np.zeros(count, dtype=bool)
            keep[sizes >= min_voxels] = True
            out = keep[labels - 1]
    return out.astype(np.uint8)
