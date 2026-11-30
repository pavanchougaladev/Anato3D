"""Mesh tests (validation plan section 5, MESH-001..007)."""

from __future__ import annotations

import json
import struct

import numpy as np
import pytest

from backend.mesh.export import export_mesh, write_obj, write_stl
from backend.mesh.generate import MeshError, decimate_mesh, mask_to_mesh
from backend.mesh.validate import compute_qa, enclosed_volume, is_watertight

SPHERE_GEOMETRY = {
    "origin_xyz_mm": [0.0, 0.0, 0.0],
    "spacing_xyz_mm": [1.0, 1.0, 1.0],
    "direction_matrix": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
    "coordinate_convention": "DICOM LPS",
    "units": "mm",
}


def _sphere_mask(n=32, radius=10.0):
    kk = np.arange(n)[:, None, None]
    jj = np.arange(n)[None, :, None]
    ii = np.arange(n)[None, None, :]
    dist = np.sqrt((kk - 16) ** 2 + (jj - 16) ** 2 + (ii - 16) ** 2)
    return (dist <= radius).astype(np.uint8)


def test_mesh001_sphere_dimensions_and_volume():
    mask = _sphere_mask(radius=10.0)
    mesh = mask_to_mesh(mask, SPHERE_GEOMETRY)
    qa = compute_qa(mesh)
    true_volume = 4.0 / 3.0 * np.pi * 10.0**3
    # Marching cubes at 0.5 level on a binary mask approximates the volume.
    assert qa.volume_mm3 == pytest.approx(true_volume, rel=0.10)
    extent = np.asarray(qa.bounds_max_mm) - np.asarray(qa.bounds_min_mm)
    assert np.allclose(extent, 20.0, atol=1.0)


def test_mesh002_bounds_match_source_mask():
    mask = _sphere_mask(radius=8.0)
    mesh = mask_to_mesh(mask, SPHERE_GEOMETRY)
    qa = compute_qa(mesh)
    # Mask voxels span [8, 24) in each axis; isosurface sits at ~0.5 voxels out.
    assert qa.bounds_min_mm[0] >= 7.0
    assert qa.bounds_max_mm[0] <= 25.0


def test_mesh003_voxel_volume_deviation_under_5pct():
    mask = _sphere_mask(radius=10.0)
    mesh = mask_to_mesh(mask, SPHERE_GEOMETRY)
    qa = compute_qa(mesh)
    voxel_volume = float(mask.sum()) * 1.0
    deviation = abs(qa.volume_mm3 - voxel_volume) / voxel_volume
    assert deviation < 0.05, f"volume deviation {deviation:.3%} exceeds 5% target"


def test_mesh004_smoothing_configurable_copy_only():
    mask = _sphere_mask(radius=8.0)
    original = mask.copy()
    mesh = mask_to_mesh(mask, SPHERE_GEOMETRY)
    smoothed = mask_to_mesh(mask, SPHERE_GEOMETRY, smoothing_iterations=5, smoothing_lambda=0.4)
    assert np.array_equal(mask, original), "source mask must not be modified"
    # Smoothing must not destroy the structure: volume stays within 20%.
    qa_orig = compute_qa(mesh)
    qa_smooth = compute_qa(smoothed)
    assert qa_smooth.volume_mm3 == pytest.approx(qa_orig.volume_mm3, rel=0.20)
    assert smoothed.settings["smoothing_iterations"] == 5


def test_mesh005_disconnected_components_reported():
    mask = _sphere_mask(radius=6.0)
    # A separate blob above the smoothing scale (the surface reconstruction
    # absorbs single voxels on purpose, see mask_to_mesh).
    kk, jj, ii = np.indices(mask.shape)
    satellite = (kk - 3) ** 2 + (jj - 3) ** 2 + (ii - 3) ** 2 <= 2.5**2
    mask[satellite] = 1
    mesh = mask_to_mesh(mask, SPHERE_GEOMETRY)
    qa = compute_qa(mesh)
    # The satellite produces its own component; nothing is deleted.
    assert qa.connected_components >= 2
    assert any("connected components" in w for w in qa.warnings)


def test_mesh006_stl_obj_export_and_reopen(tmp_path):
    mask = _sphere_mask(radius=6.0)
    mesh = mask_to_mesh(mask, SPHERE_GEOMETRY)
    paths = export_mesh(
        mesh,
        tmp_path / "mesh1",
        mesh_id="mesh-1",
        segmentation_id="seg-1",
        source_mask_path="/x/mask.nrrd",
        job_id="job-1",
        formats=("stl", "obj"),
    )
    stl = tmp_path / "mesh1" / "model.stl"
    obj = tmp_path / "mesh1" / "model.obj"
    assert stl.exists() and obj.exists()

    # Reopen STL: header + count + triangles.
    raw = stl.read_bytes()
    count = struct.unpack("<I", raw[80:84])[0]
    assert count == mesh.faces.shape[0]
    assert len(raw) == 84 + count * 50

    # Reopen OBJ: face indices stay within vertex range.
    obj_lines = (tmp_path / "mesh1" / "model.obj").read_text().splitlines()
    n_verts = sum(1 for line in obj_lines if line.startswith("v "))
    max_index = max(
        int(tok.split("/")[0])
        for line in obj_lines
        if line.startswith("f ")
        for tok in line.split()[1:]
    )
    assert max_index <= n_verts

    sidecar = json.loads((tmp_path / "mesh1" / "metadata.json").read_text())
    assert sidecar["units"]["length"] == "mm"
    assert sidecar["coordinate_convention"] == "DICOM LPS"
    assert sidecar["segmentation_id"] == "seg-1"
    assert sidecar["processing"]["method"].startswith("marching_cubes")


def test_mesh007_empty_mask_fails_safely():
    empty = np.zeros((8, 8, 8), dtype=np.uint8)
    with pytest.raises(MeshError):
        mask_to_mesh(empty, SPHERE_GEOMETRY)


def test_mesh007b_non_3d_mask_fails():
    with pytest.raises(MeshError):
        mask_to_mesh(np.zeros((8, 8)), SPHERE_GEOMETRY)


def test_mesh007c_uniform_mask_extracts_volume_boundary():
    # A segmentation that floods the whole field of view has no interior
    # boundary; the volume boundary is extracted instead of raising.
    mask = np.ones((8, 8, 8), dtype=np.uint8)
    mesh = mask_to_mesh(mask, SPHERE_GEOMETRY)
    qa = compute_qa(mesh)
    assert mesh.settings["padding_voxels"] == 1
    assert qa.watertight is True
    assert qa.volume_mm3 == pytest.approx(8.0**3, rel=0.05)
    assert qa.bounds_min_mm == pytest.approx([-0.5, -0.5, -0.5], abs=1e-6)
    assert qa.bounds_max_mm == pytest.approx([7.5, 7.5, 7.5], abs=1e-6)


def test_decimation_reduces_and_keeps_shape():
    mask = _sphere_mask(radius=10.0)
    mesh = mask_to_mesh(mask, SPHERE_GEOMETRY)
    reduced = decimate_mesh(mesh, 0.5)
    assert reduced.vertices.shape[0] < mesh.vertices.shape[0]
    qa_full = compute_qa(mesh)
    qa_red = compute_qa(reduced)
    assert qa_red.volume_mm3 == pytest.approx(qa_full.volume_mm3, rel=0.25)
    assert reduced.settings["decimated"] is True


def test_decimation_hits_requested_vertex_budget():
    mesh = mask_to_mesh(_sphere_mask(radius=10.0), SPHERE_GEOMETRY)
    reduced = decimate_mesh(mesh, 0.5)
    assert reduced.vertices.shape[0] == pytest.approx(mesh.vertices.shape[0] * 0.5, rel=0.15)
    # The surface stays connected: faces survive roughly with the vertices.
    assert reduced.faces.shape[0] > 0.4 * mesh.faces.shape[0]


def test_watertight_sphere():
    mask = _sphere_mask(radius=10.0)
    mesh = mask_to_mesh(mask, SPHERE_GEOMETRY)
    # Marching cubes on a fully-enclosed volume yields a closed surface.
    assert is_watertight(mesh)
    qa = compute_qa(mesh)
    assert qa.watertight is True


def test_enclosed_volume_matches_watertight_expectation():
    mask = _sphere_mask(radius=6.0)
    mesh = mask_to_mesh(mask, SPHERE_GEOMETRY)
    vol = enclosed_volume(mesh)
    assert vol == pytest.approx(4.0 / 3.0 * np.pi * 6.0**3, rel=0.20)
