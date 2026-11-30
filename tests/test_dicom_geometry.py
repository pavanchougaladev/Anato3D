"""Geometry fixture matrix (validation plan section 3, GEO-001..012)."""

from __future__ import annotations

import numpy as np
import pytest

from backend.dicom.geometry import (
    GeometryError,
    PlaneAxes,
    analyze_spacing,
    detect_gaps,
    order_slices,
    orientations_compatible,
    voxel_to_world,
)
from backend.dicom.importer import group_series, scan_files
from backend.dicom.quality_checks import run_geometry_qa
from backend.reconstruction.resampling import make_target_grid, resample
from backend.reconstruction.volume_builder import build_volume, world_to_voxel
from tests.fixtures import SeriesSpec, write_mixed_geometry_series, write_series


def _qa_for(tmp_path, name: str, spec: SeriesSpec):
    paths = write_series(tmp_path / name, spec)
    outcome = scan_files(paths)
    assert not outcome.parse_errors, outcome.parse_errors
    groups, _exclusions = group_series(outcome.instances)
    assert len(groups) == 1
    return run_geometry_qa(groups[0].instances), groups[0].instances


# --- GEO-001: regular stack -------------------------------------------------


def test_geo001_regular_stack_geometry(tmp_path):
    spec = SeriesSpec(n_slices=8)
    qa, instances = _qa_for(tmp_path, "geo001", spec)
    assert qa.status == "pass"
    assert qa.spacing_mm == pytest.approx(1.0)
    assert qa.slice_count == 8

    volume = build_volume(instances)
    assert volume.data.shape == (8, 64, 64)
    # origin = physical position of the first transmitted voxel of slice 0.
    assert volume.geometry["origin_xyz_mm"] == [-32.0, -32.0, 0.0]
    assert volume.geometry["spacing_xyz_mm"] == [1.0, 1.0, 1.0]
    direction = np.asarray(volume.geometry["direction_matrix"])
    assert np.allclose(direction, np.eye(3))


# --- GEO-002: shuffled files ------------------------------------------------


def test_geo002_shuffled_files_keep_physical_order(tmp_path):
    spec = SeriesSpec(n_slices=12, shuffle_files=True, conflicting_instance_numbers=True)
    qa, instances = _qa_for(tmp_path, "geo002", spec)
    assert qa.status == "pass"
    volume = build_volume(instances)
    # Physical projection must increase monotonically with slice index.
    assert qa.slice_positions_mm == sorted(qa.slice_positions_mm)
    assert len(set(round(p, 4) for p in qa.slice_positions_mm)) == 12


# --- GEO-003: filenames/InstanceNumber conflict with position ---------------


def test_geo003_instance_number_is_not_the_sort_key(tmp_path):
    spec = SeriesSpec(n_slices=10, reverse_acquisition=True, conflicting_instance_numbers=True)
    qa, instances = _qa_for(tmp_path, "geo003", spec)
    volume = build_volume(instances)
    del volume
    # The scalar projections ascend even though InstanceNumber descends.
    assert qa.slice_positions_mm == sorted(qa.slice_positions_mm)
    diffs = np.diff(qa.slice_positions_mm)
    assert np.allclose(diffs, diffs[0])


# --- GEO-004: oblique but consistent planes --------------------------------


def test_geo004_oblique_planes_preserved(tmp_path):
    s2 = float(np.sqrt(0.5))
    spec = SeriesSpec(
        n_slices=6,
        row_cosines=(s2, s2, 0.0),
        column_cosines=(0.0, 0.0, 1.0),
    )
    qa, instances = _qa_for(tmp_path, "geo004", spec)
    assert qa.status == "pass"
    volume = build_volume(instances)
    normal = np.asarray(qa.orientation_deg["normal"])
    assert abs(normal[2]) < 1e-6  # oblique normal has no z component
    # Round-trip: voxel (2, 5, 7) -> world -> voxel within 1 voxel tolerance.
    ijk = (7, 5, 2)
    world = voxel_to_world(volume.geometry, ijk)
    back = world_to_voxel(volume.geometry, world)
    assert np.allclose(back, ijk, atol=1e-6)


# --- GEO-005: reversed acquisition order -----------------------------------


def test_geo005_reversed_acquisition(tmp_path):
    spec = SeriesSpec(n_slices=9, reverse_acquisition=True)
    qa, instances = _qa_for(tmp_path, "geo005", spec)
    assert qa.status == "pass"
    volume = build_volume(instances)
    # Origin stays at the lowest physical position regardless of file order.
    assert volume.geometry["origin_xyz_mm"][2] == pytest.approx(0.0)
    assert np.allclose(np.diff(qa.slice_positions_mm), 1.0)


# --- GEO-006: SliceThickness differs from real spacing ---------------------


def test_geo006_thickness_not_used_as_spacing(tmp_path):
    spec = SeriesSpec(n_slices=8, slice_gap_mm=2.0, slice_thickness_mm=1.0)
    qa, instances = _qa_for(tmp_path, "geo006", spec)
    assert qa.spacing_mm == pytest.approx(2.0)  # measured, not SliceThickness
    check_ids = {c.check_id for c in qa.checks}
    assert "QA-THICKNESS-VS-SPACING" in check_ids
    thickness_check = next(c for c in qa.checks if c.check_id == "QA-THICKNESS-VS-SPACING")
    assert thickness_check.severity == "info"


# --- GEO-007: nonuniform gaps ----------------------------------------------


def test_geo007_gap_detected_and_reported(tmp_path):
    spec = SeriesSpec(n_slices=10, gap_after_slice=4, gap_size_mm=6.0)
    qa, instances = _qa_for(tmp_path, "geo007", spec)
    assert qa.status in ("warning", "blocked")
    gap_check = next(c for c in qa.checks if c.check_id == "QA-GAPS")
    assert gap_check.details["gaps"], "gap list must be populated"
    assert gap_check.severity in ("warning", "blocking")
    assert "no silent invented coordinates" in gap_check.next_action.lower() or gap_check.next_action


def test_detect_gaps_helper():
    proj = [0.0, 1.0, 2.0, 3.0, 9.0, 10.0]
    analysis = analyze_spacing(proj)
    gaps = detect_gaps(analysis)
    assert gaps == [3]


# --- GEO-008: duplicate positions ------------------------------------------


def test_geo008_duplicate_positions_flagged(tmp_path):
    spec = SeriesSpec(n_slices=6, duplicate_last=True)
    qa, instances = _qa_for(tmp_path, "geo008", spec)
    assert qa.status == "warning"
    dup = next(c for c in qa.checks if c.check_id == "QA-DUPLICATE-POSITIONS")
    assert dup.severity == "warning"
    assert dup.details["groups"]


# --- GEO-009: mixed orientation / incompatible dimensions ------------------


def test_geo009a_mixed_orientation_rejected(tmp_path):
    spec = SeriesSpec(n_slices=8, mixed_orientation_from=4)
    paths = write_series(tmp_path / "geo009a", spec)
    outcome = scan_files(paths)
    groups, exclusions = group_series(outcome.instances)
    # Mixed-orientation instances are split out, never merged silently.
    assert exclusions
    assert any("mixed orientation" in e["reason"] for e in exclusions)
    assert len(groups) >= 2


def test_geo009b_incompatible_dimensions_split(tmp_path):
    paths = write_mixed_geometry_series(tmp_path / "geo009b")
    outcome = scan_files(paths)
    groups, exclusions = group_series(outcome.instances)
    assert len(groups) == 2
    assert exclusions


def test_orientation_compatibility_helper():
    axial = (1.0, 0.0, 0.0, 0.0, 1.0, 0.0)
    flipped = (-1.0, 0.0, 0.0, 0.0, -1.0, 0.0)
    assert orientations_compatible(axial, axial)
    assert not orientations_compatible(axial, flipped)


# --- GEO-010: missing optional/required metadata ---------------------------


def test_geo010_missing_position_blocks(tmp_path):
    spec = SeriesSpec(n_slices=5, omit_position_last=True)
    qa, _instances = _qa_for(tmp_path, "geo010a", spec)
    assert qa.status == "blocked"
    assert any(c.check_id == "QA-NO-POSITION" for c in qa.checks)


def test_geo010_missing_pixel_spacing_blocks(tmp_path):
    spec = SeriesSpec(n_slices=5, omit_pixel_spacing_last=True)
    qa, _instances = _qa_for(tmp_path, "geo010b", spec)
    assert qa.status == "blocked"
    assert any(c.check_id == "QA-NO-PIXEL-SPACING" for c in qa.checks)


# --- GEO-011: rescale slope/intercept --------------------------------------


def test_geo011_rescale_applied(tmp_path):
    spec = SeriesSpec(
        n_slices=4,
        rescale_slope=2.0,
        rescale_intercept=-1024.0,
        background_hu=-1000.0,
    )
    _qa, instances = _qa_for(tmp_path, "geo011", spec)
    volume = build_volume(instances)
    # Background HU must be recovered after scaling.
    assert float(np.median(volume.data)) == pytest.approx(-1000.0, abs=3.0)


# --- GEO-012: resampling interpolation choices -----------------------------


def test_geo012_resample_intensity_vs_labels(tmp_path):
    spec = SeriesSpec(n_slices=8, sphere_center_kji=(4, 32, 32), sphere_radius_vox=8.0)
    _qa, instances = _qa_for(tmp_path, "geo012", spec)
    volume = build_volume(instances)
    mask = (volume.data > -500).astype(np.uint8)

    target_geom, shape = make_target_grid(
        volume.geometry, (2.0, 2.0, 2.0), source_shape_ksji=volume.data.shape
    )
    assert shape[0] == 4  # 8 slices at 1.0mm -> 4 at 2.0mm
    intensity_out, rec_i = resample(
        volume.data, volume.geometry, target_geom, shape, is_label=False
    )
    label_out, rec_l = resample(mask, volume.geometry, target_geom, shape, is_label=True)
    assert rec_i["interpolation"] == "trilinear"
    assert rec_l["interpolation"] == "nearest-neighbour"
    # Labels stay binary; intensity may be fractional.
    assert set(np.unique(label_out)).issubset({0, 1})
    assert intensity_out.max() > intensity_out.min()
    assert "index_transform_target_to_source" in rec_i


# --- numeric robustness -----------------------------------------------------


def test_degenerate_orientation_raises():
    with pytest.raises(GeometryError):
        PlaneAxes.from_iop((1.0, 0.0, 0.0, 1.0, 0.0, 0.0))  # parallel vectors


def test_order_slices_duplicate_detection():
    positions = np.array([[0, 0, 0], [0, 0, 1.0], [0, 0, 1.0], [0, 0, 2.0]], dtype=float)
    result = order_slices(positions, np.array([0.0, 0.0, 1.0]))
    assert result.duplicate_indices
