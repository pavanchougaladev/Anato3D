"""Baseline segmentation: documented thresholding + connected components.

This is the MVP fallback named in TRD section 6 when no pretrained model is
available for the target organ. It is intentionally simple, deterministic and
fully documented in its output metadata.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import ndimage
from skimage import filters

from backend.segmentation.correction import fill_holes_all_planes

BASELINE_MODEL_VERSION = "baseline-threshold-cc-1.0"

# Default CT soft-tissue window used by the baseline (HU). Spleen sits around
# 30-60 HU; the window deliberately favors recall over precision because the
# product requires reviewable segmentation with manual correction (PRD goals).
DEFAULT_CT_WINDOW_HU = (-100.0, 300.0)

ORGAN_PRESETS: dict[str, dict] = {
    "spleen": {
        "modality": "CT",
        "window_hu": DEFAULT_CT_WINDOW_HU,
        "min_component_voxels": 200,
        "description": "CT soft-tissue window, largest connected component in the left upper abdomen region",
        "region_of_interest": "left_upper_quadrant",
    },
    "liver": {
        "modality": "CT",
        "window_hu": DEFAULT_CT_WINDOW_HU,
        "min_component_voxels": 200,
        "description": "CT soft-tissue window, largest connected component in the right upper abdomen region",
        "region_of_interest": "right_upper_quadrant",
    },
}


@dataclass
class BaselineResult:
    """Output of the baseline segmentation stage."""

    mask: np.ndarray  # (k, j, i) uint8 {0, 1}
    method: str
    model_version: str
    parameters: dict


def _seed_voxel_from_roi(data: np.ndarray, roi: str | None, shape: tuple[int, int, int]) -> tuple[int, int, int] | None:
    """Compute an approximate seed voxel from a region-of-interest string.

    The ROI strings used by organ presets describe approximate locations
    in the volume; this function maps them to a center voxel in that
    general region so that the connected-component selection is biased
    toward the expected anatomy instead of always picking the absolute
    largest component anywhere in the volume.
    """
    if roi is None:
        return None
    k, j, i = shape
    # Normalized positions within the volume (0.0 .. 1.0)
    if roi == "left_upper_quadrant":
        # Left side (low i), upper half (high k), middle j
        return (k // 2 + k // 4, j // 2, i // 4)
    elif roi == "right_upper_quadrant":
        # Right side (high i), upper half (high k), middle j
        return (k // 2 + k // 4, j // 2, i * 3 // 4)
    elif roi == "left_lower_quadrant":
        # Left side (low i), lower half (low k), middle j
        return (k // 4, j // 2, i // 4)
    elif roi == "right_lower_quadrant":
        # Right side (high i), lower half (low k), middle j
        return (k // 4, j // 2, i * 3 // 4)
    else:
        # Unknown ROI — fall back to upper-center
        return (k // 2 + k // 4, j // 2, i // 2)


def segment_threshold(
    volume: np.ndarray,
    *,
    window_hu: tuple[float, float] = DEFAULT_CT_WINDOW_HU,
    value_units: str = "HU",
    min_component_voxels: int = 200,
    use_largest_component: bool = True,
    organ: str | None = None,
    seed_voxel: tuple[int, int, int] | None = None,
) -> BaselineResult:
    """Documented threshold + connected-component baseline.

    `window_hu` is a CT Hounsfield window and is applied only when
    `value_units == "HU"`. Volumes without CT calibration (e.g. MRI) derive
    their foreground threshold from the data itself with Otsu's method, because
    a Hounsfield window on raw values selects the background and floods the
    whole field of view (TRD section 6).
    """
    data = np.asarray(volume, dtype=np.float32)
    lo, hi = float(window_hu[0]), float(window_hu[1])
    if lo >= hi:
        raise ValueError("window lower bound must be below upper bound")

    threshold_value: float | None = None
    if value_units == "HU":
        assumed_units = "HU"
        threshold_method = "fixed_window_hu"
        binary = (data >= lo) & (data <= hi)
        window_used = [lo, hi]
    else:
        # No CT calibration: a Hounsfield window is meaningless on raw values,
        # so pick the foreground threshold from the data (Otsu) instead.
        assumed_units = "raw"
        threshold_method = "otsu"
        threshold_value = float(filters.threshold_otsu(data))
        binary = data > threshold_value
        window_used = [threshold_value, float(data.max())]
    # Seal cavities 3D *and* per plane: a 3D-only fill leaves holes wherever a
    # pocket escapes through a thin channel, which renders as a spongy mask
    # (and as hundreds of internal surfaces on the mesh).
    binary = fill_holes_all_planes(binary)

    labels, count = ndimage.label(binary)
    components: list[dict] = []
    kept: np.ndarray
    seed_hit = False
    if count == 0:
        kept = np.zeros_like(binary, dtype=bool)
    else:
        sizes = ndimage.sum(binary, labels, index=np.arange(1, count + 1))
        order = np.argsort(sizes)[::-1]
        for rank, comp_idx in enumerate(order[:5], start=1):
            components.append(
                {
                    "rank": rank,
                    "voxels": int(sizes[comp_idx]),
                    "volume_mm3_estimate": None,  # filled by caller with spacing
                }
            )
        # Use seed_voxel if provided (from organ ROI), otherwise fall back
        # to the current logic (largest component or threshold-based).
        if seed_voxel is not None:
            seed_label = labels[tuple(int(v) for v in seed_voxel)]
            if seed_label > 0:
                kept = labels == seed_label
                seed_hit = True
            elif use_largest_component:
                # The ROI seed is an approximation and can land outside every
                # thresholded component (e.g. small volumes, sphere-like test
                # data). Never return a silently empty mask — fall back to the
                # largest component, matching the "delete nothing silently"
                # rule below (TRD section 6).
                kept = labels == (int(order[0]) + 1)
            else:
                kept = np.zeros_like(binary, dtype=bool)
        elif use_largest_component:
            kept = labels == (int(order[0]) + 1)
        else:
            kept = sizes[labels - 1] >= min_component_voxels if count else binary
            kept = np.asarray(kept, dtype=bool) & binary
        if min_component_voxels > 0 and use_largest_component:
            if int(kept.sum()) < min_component_voxels:
                # Keep it anyway but note that it is below the minimum size;
                # do not silently delete potentially valid anatomy (TRD 6).
                pass

    mask = kept.astype(np.uint8)
    params = {
        "window": window_used,
        "window_units": assumed_units,
        "threshold_method": threshold_method,
        "threshold_value": threshold_value,
        "value_units_detected": value_units,
        "min_component_voxels": min_component_voxels,
        "largest_component": use_largest_component and seed_voxel is None,
        "seed_voxel": list(seed_voxel) if seed_voxel else None,
        "seed_missed_fallback_to_largest": bool(seed_voxel is not None and count and not seed_hit),
        "organ_preset": organ,
        "components_considered": components,
        "postprocessing": ["binary_fill_holes_3d", "binary_fill_holes_all_planes"],
    }
    return BaselineResult(
        mask=mask,
        method="threshold+connected_components",
        model_version=BASELINE_MODEL_VERSION,
        parameters=params,
    )


def segment_organ(volume: np.ndarray, organ: str, *, value_units: str = "HU") -> BaselineResult:
    """Run the preset baseline for a named organ (MVP: spleen or liver)."""
    preset = ORGAN_PRESETS.get(organ.lower())
    if preset is None:
        raise ValueError(
            f"unknown organ {organ!r}; supported: {sorted(ORGAN_PRESETS)} — "
            "MVP scope locks one CT organ (PRD section 6)"
        )
    if preset["modality"] != "CT" and value_units == "HU":
        raise ValueError("organ preset expects a CT volume")
    # Use the organ's ROI to bias the connected-component selection toward
    # the expected anatomy (e.g. spleen in the left upper quadrant) instead of
    # always picking the absolute largest component anywhere in the volume.
    seed = _seed_voxel_from_roi(None, preset.get("region_of_interest"), volume.shape)
    return segment_threshold(
        volume,
        window_hu=tuple(preset["window_hu"]),
        value_units=value_units,
        min_component_voxels=int(preset["min_component_voxels"]),
        organ=organ.lower(),
        seed_voxel=seed,
    )
