"""Segmentation evaluation metrics (validation plan section 4).

Implements Dice, IoU, HD95, average symmetric surface distance, relative
volume error, sensitivity and precision. Empty-mask conventions are explicit:
- both masks empty        -> perfect agreement (1.0 / 0.0 mm), flagged
- one mask empty, one not -> worst case (0.0 / inf), flagged
such cases are reported separately and never hidden in averages.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy import ndimage


@dataclass
class SegmentationMetrics:
    """Quantitative comparison between prediction and reference."""

    dice: float
    iou: float
    sensitivity: float
    precision: float
    hd95_mm: float | None
    average_surface_distance_mm: float | None
    volume_error_pct: float | None
    predicted_voxels: int
    reference_voxels: int
    edge_case: str | None = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "dice": self.dice,
            "iou": self.iou,
            "sensitivity": self.sensitivity,
            "precision": self.precision,
            "hd95_mm": self.hd95_mm,
            "average_surface_distance_mm": self.average_surface_distance_mm,
            "volume_error_pct": self.volume_error_pct,
            "predicted_voxels": self.predicted_voxels,
            "reference_voxels": self.reference_voxels,
            "edge_case": self.edge_case,
            "notes": self.notes,
        }


def _surface(mask: np.ndarray) -> np.ndarray:
    """Boolean array marking boundary voxels of a binary mask."""
    struct = ndimage.generate_binary_structure(3, 1)
    eroded = ndimage.binary_erosion(mask, structure=struct, border_value=0)
    return mask & ~eroded


def _surface_distances(
    a_surface: np.ndarray, b_surface: np.ndarray, spacing_kji: tuple[float, float, float]
) -> np.ndarray:
    """Distances from each surface voxel of `a` to the nearest voxel of `b` (mm)."""
    if not a_surface.any() or not b_surface.any():
        return np.empty(0, dtype=np.float64)
    # EDT of the complement gives distance to nearest True voxel of b.
    dt = ndimage.distance_transform_edt(~b_surface, sampling=spacing_kji)
    return dt[a_surface]


def compute_metrics(
    predicted: np.ndarray,
    reference: np.ndarray,
    *,
    spacing_xyz_mm: tuple[float, float, float] = (1.0, 1.0, 1.0),
) -> SegmentationMetrics:
    """Compare a predicted mask against a reference annotation.

    Masks are 3D arrays in (k, j, i) order; `spacing_xyz_mm` is (z, y, x)
    physical spacing so distances come back in millimetres.
    """
    pred = np.asarray(predicted).astype(bool)
    ref = np.asarray(reference).astype(bool)
    if pred.shape != ref.shape:
        raise ValueError(f"shape mismatch: predicted {pred.shape} vs reference {ref.shape}")

    spacing_kji = (float(spacing_xyz_mm[0]), float(spacing_xyz_mm[1]), float(spacing_xyz_mm[2]))
    pred_count = int(pred.sum())
    ref_count = int(ref.sum())
    notes: list[str] = []

    if pred_count == 0 and ref_count == 0:
        return SegmentationMetrics(
            dice=1.0,
            iou=1.0,
            sensitivity=1.0,
            precision=1.0,
            hd95_mm=0.0,
            average_surface_distance_mm=0.0,
            volume_error_pct=0.0,
            predicted_voxels=0,
            reference_voxels=0,
            edge_case="both_empty",
            notes=["both masks empty; reported as perfect agreement per declared convention"],
        )
    if pred_count == 0 or ref_count == 0:
        return SegmentationMetrics(
            dice=0.0,
            iou=0.0,
            sensitivity=0.0 if pred_count == 0 else 1.0,
            precision=1.0 if pred_count == 0 else 0.0,
            hd95_mm=None,
            average_surface_distance_mm=None,
            volume_error_pct=None,
            predicted_voxels=pred_count,
            reference_voxels=ref_count,
            edge_case="one_empty",
            notes=[
                "one mask is empty; surface distances and volume error are undefined "
                "and must be reported separately from averages (validation plan section 4)"
            ],
        )

    tp = int(np.count_nonzero(pred & ref))
    fp = int(np.count_nonzero(pred & ~ref))
    fn = int(np.count_nonzero(~pred & ref))
    union = tp + fp + fn

    dice = 2.0 * tp / (2 * tp + fp + fn) if (2 * tp + fp + fn) else 1.0
    iou = tp / union if union else 1.0
    sensitivity = tp / (tp + fn) if (tp + fn) else 1.0
    precision = tp / (tp + fp) if (tp + fp) else 1.0
    volume_error = 100.0 * (pred_count - ref_count) / ref_count if ref_count else None

    pred_surface = _surface(pred)
    ref_surface = _surface(ref)
    d_pred_to_ref = _surface_distances(pred_surface, ref_surface, spacing_kji)
    d_ref_to_pred = _surface_distances(ref_surface, pred_surface, spacing_kji)
    combined = np.concatenate([d_pred_to_ref, d_ref_to_pred])
    if combined.size == 0:
        hd95 = None
        assd = None
        notes.append("surface distance computation produced no samples")
    else:
        hd95 = float(np.percentile(combined, 95))
        assd = float(combined.mean())

    return SegmentationMetrics(
        dice=float(dice),
        iou=float(iou),
        sensitivity=float(sensitivity),
        precision=float(precision),
        hd95_mm=hd95,
        average_surface_distance_mm=assd,
        volume_error_pct=float(volume_error) if volume_error is not None else None,
        predicted_voxels=pred_count,
        reference_voxels=ref_count,
        notes=notes,
    )


def aggregate(metrics_list: list[SegmentationMetrics]) -> dict:
    """Aggregate per-case metrics excluding flagged edge cases from averages."""
    clean = [m for m in metrics_list if m.edge_case is None]
    edge = [m for m in metrics_list if m.edge_case is not None]

    def _agg(values: list[float | None]) -> dict:
        arr = [v for v in values if v is not None]
        if not arr:
            return {"mean": None, "median": None, "min": None, "max": None, "n": 0}
        data = np.asarray(arr, dtype=float)
        return {
            "mean": float(data.mean()),
            "median": float(np.median(data)),
            "min": float(data.min()),
            "max": float(data.max()),
            "n": int(data.size),
        }

    return {
        "cases_total": len(metrics_list),
        "cases_in_aggregates": len(clean),
        "edge_cases_excluded": [
            {
                "edge_case": m.edge_case,
                "predicted_voxels": m.predicted_voxels,
                "reference_voxels": m.reference_voxels,
            }
            for m in edge
        ],
        "dice": _agg([m.dice for m in clean]),
        "iou": _agg([m.iou for m in clean]),
        "hd95_mm": _agg([m.hd95_mm for m in clean]),
        "average_surface_distance_mm": _agg([m.average_surface_distance_mm for m in clean]),
        "volume_error_pct": _agg([m.volume_error_pct for m in clean]),
        "sensitivity": _agg([m.sensitivity for m in clean]),
        "precision": _agg([m.precision for m in clean]),
    }
