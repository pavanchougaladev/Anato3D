"""Geometry quality checks producing the pass/warning/blocked QA report.

Each check records condition, impact and next action so the UI can show an
explanation instead of a generic banner (UI/UX brief section 6).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from backend.dicom.geometry import (
    DUPLICATE_POS_TOL_MM,
    GeometryError,
    PlaneAxes,
    SpacingAnalysis,
    analyze_spacing,
    detect_gaps,
    orientations_compatible,
    order_slices,
)
from backend.dicom.metadata import ParsedInstance

STATUS_PASS = "pass"
STATUS_WARNING = "warning"
STATUS_BLOCKED = "blocked"

SEVERITY_INFO = "info"
SEVERITY_WARNING = "warning"
SEVERITY_BLOCKING = "blocking"


@dataclass
class QACheck:
    check_id: str
    severity: str
    title: str
    condition: str
    impact: str
    next_action: str
    details: dict = field(default_factory=dict)


@dataclass
class GeometryQA:
    """Full geometry quality report for one series (FR-04)."""

    status: str
    checks: list[QACheck]
    slice_positions_mm: list[float]
    spacing_mm: float | None
    slice_count: int
    orientation_deg: dict | None = None
    spacing_analysis: SpacingAnalysis | None = None
    order: list[int] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "checks": [
                {
                    "check_id": c.check_id,
                    "severity": c.severity,
                    "title": c.title,
                    "condition": c.condition,
                    "impact": c.impact,
                    "next_action": c.next_action,
                    "details": c.details,
                }
                for c in self.checks
            ],
            "slice_positions_mm": self.slice_positions_mm,
            "spacing_mm": self.spacing_mm,
            "slice_count": self.slice_count,
            "orientation_deg": self.orientation_deg,
        }


def _status_from_checks(checks: list[QACheck]) -> str:
    if any(c.severity == SEVERITY_BLOCKING for c in checks):
        return STATUS_BLOCKED
    if any(c.severity == SEVERITY_WARNING for c in checks):
        return STATUS_WARNING
    return STATUS_PASS


def _iop_degrees(axes: PlaneAxes) -> dict:
    def _deg(vec: np.ndarray) -> list[float]:
        return [round(float(v), 6) for v in vec]

    return {
        "row": _deg(axes.row),
        "column": _deg(axes.column),
        "normal": _deg(axes.normal),
        "axial_deviation_deg": round(
            float(np.degrees(np.arccos(np.clip(abs(axes.normal[2]), -1.0, 1.0)))), 3
        ),
    }


def run_geometry_qa(instances: list[ParsedInstance]) -> GeometryQA:
    """Run the full geometry QA gate on one parsed series (GEO-001..012)."""
    checks: list[QACheck] = []

    if not instances:
        return GeometryQA(
            status=STATUS_BLOCKED,
            checks=[
                QACheck(
                    check_id="QA-EMPTY",
                    severity=SEVERITY_BLOCKING,
                    title="Series has no instances",
                    condition="No parsable DICOM instances were grouped into this series.",
                    impact="No volume can be reconstructed.",
                    next_action="Import at least one valid single-frame image for this series.",
                )
            ],
            slice_positions_mm=[],
            spacing_mm=None,
            slice_count=0,
        )

    # --- required geometry metadata (GEO-010) -----------------------------
    missing_geom = [
        i for i, inst in enumerate(instances) if inst.position is None or inst.orientation is None
    ]
    if missing_geom:
        checks.append(
            QACheck(
                check_id="QA-NO-POSITION",
                severity=SEVERITY_BLOCKING,
                title="Missing spatial metadata",
                condition=f"{len(missing_geom)} instance(s) lack ImagePositionPatient/ImageOrientationPatient.",
                impact="Physical slice order cannot be established; reconstructing would invent coordinates.",
                next_action="Re-export the series with full geometry tags, or exclude the affected instances.",
                details={"instance_indices": missing_geom[:50]},
            )
        )
        return GeometryQA(
            status=_status_from_checks(checks),
            checks=checks,
            slice_positions_mm=[],
            spacing_mm=None,
            slice_count=len(instances),
        )

    missing_spacing = [i for i, inst in enumerate(instances) if inst.pixel_spacing is None]
    if missing_spacing:
        checks.append(
            QACheck(
                check_id="QA-NO-PIXEL-SPACING",
                severity=SEVERITY_BLOCKING,
                title="Missing PixelSpacing",
                condition=f"{len(missing_spacing)} instance(s) lack PixelSpacing (0028,0030).",
                impact="Physical scale is unknown; measurements would be meaningless.",
                next_action="Provide PixelSpacing in the source series or mark it unsupported.",
                details={"instance_indices": missing_spacing[:50]},
            )
        )

    # --- dimension / spacing compatibility (GEO-009) ----------------------
    ref = instances[0]
    dims_mismatch = [
        i
        for i, inst in enumerate(instances)
        if (inst.rows, inst.columns) != (ref.rows, ref.columns)
    ]
    if dims_mismatch:
        checks.append(
            QACheck(
                check_id="QA-DIMS-MISMATCH",
                severity=SEVERITY_BLOCKING,
                title="Incompatible image dimensions",
                condition=f"{len(dims_mismatch)} instance(s) differ from {ref.rows}x{ref.columns}.",
                impact="Instances cannot share one voxel grid.",
                next_action="Split the series by dimensions or exclude the mismatching files.",
                details={"instance_indices": dims_mismatch[:50]},
            )
        )

    mixed_orientation = [
        i
        for i, inst in enumerate(instances)
        if inst.orientation is not None and not orientations_compatible(ref.orientation, inst.orientation)
    ]
    if mixed_orientation:
        checks.append(
            QACheck(
                check_id="QA-MIXED-ORIENTATION",
                severity=SEVERITY_BLOCKING,
                title="Mixed orientation vectors",
                condition=f"{len(mixed_orientation)} instance(s) have orientation vectors incompatible with the reference plane.",
                impact="Merging them into one volume would produce an anatomically misleading result.",
                next_action="Split into separate series (do not merge); verify acquisition and re-import.",
                details={"instance_indices": mixed_orientation[:50]},
            )
        )

    spacing_mismatch = [
        i
        for i, inst in enumerate(instances)
        if inst.pixel_spacing is not None
        and ref.pixel_spacing is not None
        and any(
            abs(a - b) > 1e-3 for a, b in zip(inst.pixel_spacing, ref.pixel_spacing)
        )
    ]
    if spacing_mismatch:
        checks.append(
            QACheck(
                check_id="QA-SPACING-MISMATCH",
                severity=SEVERITY_BLOCKING,
                title="Inconsistent pixel spacing",
                condition=f"{len(spacing_mismatch)} instance(s) report different PixelSpacing.",
                impact="A uniform grid cannot represent the series without resampling.",
                next_action="Exclude the mismatching instances or resample explicitly with a recorded transform.",
                details={"instance_indices": spacing_mismatch[:50]},
            )
        )

    if _status_from_checks(checks) == STATUS_BLOCKED:
        return GeometryQA(
            status=STATUS_BLOCKED,
            checks=checks,
            slice_positions_mm=[],
            spacing_mm=None,
            slice_count=len(instances),
        )

    # --- orientation derivation and ordering ------------------------------
    axes = PlaneAxes.from_iop(ref.orientation)
    positions = np.array([inst.position for inst in instances], dtype=float)
    order_result = order_slices(positions, axes.normal)
    orientation_deg = _iop_degrees(axes)

    # --- duplicates (GEO-008) --------------------------------------------
    if order_result.duplicate_indices:
        dup_original = [
            [order_result.order[i] for i in group] for group in order_result.duplicate_indices
        ]
        checks.append(
            QACheck(
                check_id="QA-DUPLICATE-POSITIONS",
                severity=SEVERITY_WARNING,
                title="Duplicate slice positions",
                condition=f"{len(order_result.duplicate_indices)} group(s) of slices share the same physical position (tolerance {DUPLICATE_POS_TOL_MM} mm).",
                impact="Duplicate frames bias reconstruction and measurements.",
                next_action="Review and remove duplicate instances before reconstructing, or accept with documentation.",
                details={"groups": dup_original[:20]},
            )
        )

    try:
        analysis = analyze_spacing(order_result.sorted_positions_mm)
    except GeometryError as exc:
        checks.append(
            QACheck(
                check_id="QA-DEGENERATE-SPACING",
                severity=SEVERITY_BLOCKING,
                title="Degenerate slice spacing",
                condition=str(exc),
                impact="The series cannot be placed on a physical grid.",
                next_action="Re-import a series with distinct slice positions.",
            )
        )
        return GeometryQA(
            status=STATUS_BLOCKED,
            checks=checks,
            slice_positions_mm=order_result.sorted_positions_mm,
            spacing_mm=None,
            slice_count=len(instances),
            orientation_deg=orientation_deg,
            order=order_result.order,
        )

    # --- gaps (GEO-007) ----------------------------------------------------
    gap_indices = detect_gaps(analysis)
    if gap_indices:
        gap_details = [
            {
                "after_slice_index": idx,
                "step_mm": round(analysis.steps_mm[idx], 4),
                "median_spacing_mm": round(analysis.median_spacing_mm, 4),
            }
            for idx in gap_indices
        ]
        max_gap = max(analysis.steps_mm[idx] for idx in gap_indices)
        blocking = max_gap > 3.0 * analysis.median_spacing_mm
        checks.append(
            QACheck(
                check_id="QA-GAPS",
                severity=SEVERITY_BLOCKING if blocking else SEVERITY_WARNING,
                title="Non-uniform slice position gaps",
                condition=f"{len(gap_indices)} inter-slice gap(s) exceed 1.25x the median spacing of {analysis.median_spacing_mm:.3f} mm.",
                impact="Large unexplained gaps can indicate missing slices; interpolating across them invents anatomy.",
                next_action="Verify no slices are missing; reconstruct only with documented acceptance of the listed gaps.",
                details={"gaps": gap_details[:50]},
            )
        )

    # --- non-uniform spacing (GEO-006/007 support) ------------------------
    if not analysis.uniform:
        checks.append(
            QACheck(
                check_id="QA-NONUNIFORM-SPACING",
                severity=SEVERITY_WARNING,
                title="Non-uniform slice spacing",
                condition=f"Slice intervals vary from {analysis.min_spacing_mm:.3f} to {analysis.max_spacing_mm:.3f} mm (median {analysis.median_spacing_mm:.3f} mm).",
                impact="The original non-uniform positions are preserved; resampling to a regular grid changes the data.",
                next_action="Accept original positions or resample explicitly and record the target grid and transform.",
                details={
                    "min_mm": analysis.min_spacing_mm,
                    "max_mm": analysis.max_spacing_mm,
                    "median_mm": analysis.median_spacing_mm,
                },
            )
        )

    # --- SliceThickness vs actual spacing (GEO-006) -----------------------
    thicknesses = [inst.slice_thickness for inst in instances if inst.slice_thickness]
    if thicknesses and abs(float(np.median(thicknesses)) - analysis.median_spacing_mm) > 1e-3:
        checks.append(
            QACheck(
                check_id="QA-THICKNESS-VS-SPACING",
                severity=SEVERITY_INFO,
                title="SliceThickness differs from actual slice-centre spacing",
                condition=f"Median SliceThickness {float(np.median(thicknesses)):.3f} mm vs measured centre spacing {analysis.median_spacing_mm:.3f} mm.",
                impact="None: reconstruction uses measured positions, not nominal thickness.",
                next_action="No action required; recorded for transparency.",
                details={
                    "slice_thickness_mm": float(np.median(thicknesses)),
                    "measured_spacing_mm": analysis.median_spacing_mm,
                },
            )
        )

    sbs = [inst.spacing_between_slices for inst in instances if inst.spacing_between_slices]
    if sbs and abs(float(np.median(sbs)) - analysis.median_spacing_mm) > 1e-3:
        checks.append(
            QACheck(
                check_id="QA-SBS-VS-SPACING",
                severity=SEVERITY_INFO,
                title="SpacingBetweenSlices differs from measured spacing",
                condition=f"Reported SpacingBetweenSlices {float(np.median(sbs)):.3f} mm vs measured {analysis.median_spacing_mm:.3f} mm.",
                impact="None: measured positions take precedence over reported metadata.",
                next_action="No action required; recorded for transparency.",
            )
        )

    return GeometryQA(
        status=_status_from_checks(checks),
        checks=checks,
        slice_positions_mm=order_result.sorted_positions_mm,
        spacing_mm=analysis.median_spacing_mm,
        slice_count=len(instances),
        orientation_deg=orientation_deg,
        spacing_analysis=analysis,
        order=order_result.order,
    )
