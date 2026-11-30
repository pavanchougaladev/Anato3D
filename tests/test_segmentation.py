"""Segmentation tests: baseline quality on the synthetic sphere, correction
revisions, mask IO round-trips and metric conventions."""

from __future__ import annotations

import numpy as np
import pytest
from scipy import ndimage

from backend.evaluation.metrics import aggregate, compute_metrics
from backend.segmentation import mask_io
from backend.segmentation.baseline import (
    BASELINE_MODEL_VERSION,
    segment_organ,
    segment_threshold,
)
from backend.segmentation.correction import apply_brush_strokes, cleanup_mask, save_revision


def _sphere_volume(n=32, center=(16, 16, 16), radius=8.0, sphere_hu=45.0, background=-1000.0):
    kk = np.arange(n)[:, None, None]
    jj = np.arange(n)[None, :, None]
    ii = np.arange(n)[None, None, :]
    dist = np.sqrt((kk - center[0]) ** 2 + (jj - center[1]) ** 2 + (ii - center[2]) ** 2)
    mask = dist <= radius
    data = np.where(mask, sphere_hu, background).astype(np.float32)
    return data, mask.astype(np.uint8)


def test_baseline_segments_sphere():
    data, truth = _sphere_volume()
    result = segment_threshold(data, window_hu=(-100.0, 300.0), value_units="HU")
    assert result.model_version == BASELINE_MODEL_VERSION
    assert result.method == "threshold+connected_components"
    metrics = compute_metrics(result.mask, truth)
    # Threshold of the exact synthetic sphere should recover it nearly perfectly.
    assert metrics.dice > 0.98
    assert result.parameters["window"] == [-100.0, 300.0]
    assert result.parameters["window_units"] == "HU"


def test_baseline_respects_non_ct_units():
    data, _truth = _sphere_volume(sphere_hu=200.0, background=-1000.0)
    result = segment_threshold(data, window_hu=(-100.0, 300.0), value_units="raw")
    # No CT calibration is assumed for raw/MR data; recorded in parameters.
    assert result.parameters["window_units"] == "raw"


def test_baseline_non_hu_derives_threshold_from_data():
    # MRI-like raw values: background 0, tissue 500, bright fluid 1500.
    data = np.zeros((16, 12, 12), dtype=np.float32)
    data[4:12, 3:9, 3:9] = 500.0
    data[6:10, 5:7, 5:7] = 1500.0
    result = segment_threshold(data, window_hu=(-100.0, 300.0), value_units="arbitrary")
    assert result.parameters["threshold_method"] == "otsu"
    assert result.parameters["window_units"] == "raw"
    assert result.parameters["value_units_detected"] == "arbitrary"
    # The mask follows the image, not the CT window (which would include the
    # zero background and flood the whole volume).
    assert int(result.mask.sum()) == 8 * 6 * 6
    assert int(result.mask.sum()) < data.size


def test_baseline_rejects_inverted_window():
    with pytest.raises(ValueError):
        segment_threshold(np.zeros((4, 4, 4)), window_hu=(100.0, -100.0))


def test_organ_preset_spleen():
    data, truth = _sphere_volume()
    result = segment_organ(data, "spleen", value_units="HU")
    assert result.parameters["organ_preset"] == "spleen"
    assert compute_metrics(result.mask, truth).dice > 0.98


def test_organ_preset_unknown_raises():
    with pytest.raises(ValueError):
        segment_organ(np.zeros((4, 4, 4)), "pancreas")


def test_brush_paint_and_erase():
    mask = np.zeros((6, 64, 64), dtype=np.uint8)
    stroke = {
        "axis": "axial",
        "index": 3,
        "points": [[32, 32]],
        "radius_mm": 5.0,
        "spacing_uv_mm": (1.0, 1.0),
        "value": 1,
    }
    painted = apply_brush_strokes(mask, [stroke])
    assert painted[3, 32, 32] == 1
    assert painted[3].sum() > 20  # disc area approx pi*25
    assert painted[0].sum() == 0  # other slices untouched

    erase = dict(stroke, value=0)
    erased = apply_brush_strokes(painted, [erase])
    assert erased[3].sum() == 0


def test_brush_rejects_bad_input():
    mask = np.zeros((4, 4, 4), dtype=np.uint8)
    with pytest.raises(Exception):
        apply_brush_strokes(mask, [{"axis": "axial", "index": 99, "points": [[1, 1]]}])
    with pytest.raises(Exception):
        apply_brush_strokes(mask, [{"axis": "axial", "index": 0, "points": [[1, 1]], "value": 2}])
    with pytest.raises(Exception):
        apply_brush_strokes(mask, [{"axis": "axial", "index": 0, "points": [[1, 1]], "radius_mm": 0}])


def test_revision_numbering_increments():
    rev1 = save_revision(np.zeros((2, 2, 2), dtype=np.uint8), previous_revisions=[], label_name="spleen", method="baseline")
    assert rev1["revision"] == 1
    rev2 = save_revision(
        np.zeros((2, 2, 2), dtype=np.uint8),
        previous_revisions=[rev1],
        label_name="spleen",
        method="manual_correction",
    )
    assert rev2["revision"] == 2
    assert rev2["derived_from"] is None  # rev1 dict has no segmentation_id key


def test_fill_holes_all_planes_seals_channel_connected_cavities():
    mask = np.zeros((12, 12, 12), dtype=np.uint8)
    mask[1:11, 1:11, 1:11] = 1
    mask[4:8, 4:6, 4:6] = 0  # cavity inside the cube
    mask[4:8, 4:6, 6:12] = 0  # thin channel from the cavity to the volume edge
    # A 3D fill alone leaves the cavity: the channel is open in 3D.
    assert not ndimage.binary_fill_holes(mask.astype(bool))[5, 5, 5]
    cleaned = cleanup_mask(mask, fill_holes=True, min_voxels=0)
    # The per-plane pass seals the channel; filling only adds background.
    assert cleaned[5, 5, 5] == 1
    assert int(cleaned.sum()) == 10 ** 3
    assert not np.any((mask > 0) & ~(cleaned > 0))


def test_baseline_fills_spongy_mask():
    data, truth = _sphere_volume()
    # A dark channel from the sphere centre to the top of the volume: open in
    # 3D (a 3D fill ignores it) but an isolated dark voxel in axial slices,
    # which is exactly the leak that renders as a spongy mask.
    data[16:32, 17, 17] = -1000.0
    result = segment_threshold(data, window_hu=(-100.0, 300.0), value_units="HU")
    assert result.mask[18, 17, 17] == 1  # interior leak sealed
    assert result.mask[30, 17, 17] == 0  # channel outside the sphere stays background
    assert int(result.mask.sum()) == int(truth.sum())
    assert "binary_fill_holes_all_planes" in result.parameters["postprocessing"]


def test_cleanup_mask_is_conservative():
    mask = np.zeros((16, 16, 16), dtype=np.uint8)
    mask[8, 8, 8] = 1  # tiny component
    mask[2:6, 2:6, 2:6] = 1  # larger component
    cleaned = cleanup_mask(mask, fill_holes=True, min_voxels=0)
    # Without min_voxels, nothing is deleted (do not remove valid anatomy).
    assert cleaned.sum() == mask.sum()
    pruned = cleanup_mask(mask, fill_holes=True, min_voxels=10)
    assert pruned.sum() == 64


def test_nrrd_roundtrip(tmp_path):
    data = np.random.default_rng(7).integers(0, 2, size=(10, 20, 30), dtype=np.uint8)
    path = mask_io.write_nrrd(
        data,
        tmp_path / "m.nrrd",
        spacing_kji=(1.5, 1.0, 1.0),
        origin_xyz=(1.0, 2.0, 3.0),
        direction_matrix=[[1, 0, 0], [0, 1, 0], [0, 0, 1]],
    )
    back = mask_io.read_nrrd(path)
    assert np.array_equal(back, data)


def test_mask_with_sidecar(tmp_path):
    mask = np.zeros((8, 8, 8), dtype=np.uint8)
    mask[2:6, 2:6, 2:6] = 1
    geometry = {
        "origin_xyz_mm": [0, 0, 0],
        "spacing_xyz_mm": [2.0, 1.0, 1.0],
        "direction_matrix": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        "coordinate_convention": "DICOM LPS",
    }
    paths = mask_io.write_mask_with_sidecar(
        mask, tmp_path / "seg1", geometry=geometry, metadata={"label_name": "spleen"}
    )
    assert paths["mask_path"].exists()
    assert paths["sidecar_path"].exists()
    import json

    sidecar = json.loads(paths["sidecar_path"].read_text())
    assert sidecar["voxel_count"] == 64
    assert sidecar["volume_mm3"] == pytest.approx(64 * 2.0)


def test_metric_empty_conventions():
    empty = np.zeros((8, 8, 8), dtype=np.uint8)
    full = np.ones((8, 8, 8), dtype=np.uint8)

    both = compute_metrics(empty, empty)
    assert both.edge_case == "both_empty"
    assert both.dice == 1.0

    one = compute_metrics(empty, full)
    assert one.edge_case == "one_empty"
    assert one.dice == 0.0
    assert one.hd95_mm is None  # undefined; not hidden in averages

    pred = empty.copy()
    pred[2:6, 2:6, 2:6] = 1
    ref = empty.copy()
    ref[2:6, 2:6, 2:6] = 1
    perfect = compute_metrics(pred, ref)
    assert perfect.dice == 1.0
    assert perfect.hd95_mm == 0.0


def test_metrics_shape_mismatch():
    with pytest.raises(ValueError):
        compute_metrics(np.zeros((4, 4, 4)), np.zeros((4, 4, 5)))


def test_aggregate_excludes_edge_cases():
    empty = np.zeros((8, 8, 8), dtype=np.uint8)
    m1 = compute_metrics(empty, empty)
    pred = np.zeros((8, 8, 8), dtype=np.uint8)
    pred[1:5, 1:5, 1:5] = 1
    ref = np.zeros((8, 8, 8), dtype=np.uint8)
    ref[1:5, 1:5, 1:5] = 1
    m2 = compute_metrics(pred, ref)
    agg = aggregate([m1, m2])
    assert agg["cases_total"] == 2
    assert agg["cases_in_aggregates"] == 1
    assert len(agg["edge_cases_excluded"]) == 1
    assert agg["dice"]["mean"] == pytest.approx(1.0)


def test_metrics_with_spacing():
    pred = np.zeros((4, 4, 4), dtype=bool)
    pred[1, 1, 1] = True
    ref = np.zeros((4, 4, 4), dtype=bool)
    ref[1, 1, 3] = True  # 2 voxels away in the i axis
    m = compute_metrics(pred, ref, spacing_xyz_mm=(2.0, 1.0, 3.0))
    # Surface distance is 2 * 3mm = 6mm along the i axis.
    assert m.hd95_mm == pytest.approx(6.0)
