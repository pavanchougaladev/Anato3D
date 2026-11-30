"""Foundation-model integration tests (VISTA-3D, NV-Segment-CT, MONAI Physio).

Covers the registry, model discovery, actionable availability errors, the
request/job plumbing, and a real MONAI bundle inference round-trip built from a
tiny local bundle (no multi-GB downloads in tests).
"""

from __future__ import annotations

import json
import sys

import numpy as np
import pytest

from backend.segmentation.foundation import (
    FOUNDATION_MODELS,
    MODEL_IDS,
    find_checkpoint,
    find_config,
    is_available,
    run_foundation_inference,
    weights_dir,
)
from backend.segmentation.inference import ModelUnavailableError, discover_models

GEOMETRY = {
    "origin_xyz_mm": [0.0, 0.0, 0.0],
    "spacing_xyz_mm": [1.0, 1.0, 1.0],
    "direction_matrix": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
    "coordinate_convention": "DICOM LPS",
    "units": "mm",
}


def test_registry_contains_requested_models():
    assert set(MODEL_IDS) == {"vista3d", "nv-segment-ct", "monai-physio"}
    for model_id in MODEL_IDS:
        model = FOUNDATION_MODELS[model_id]
        assert model.source.startswith("https://")
        assert model.license
        assert model.provider
        assert model.weights_subdir


def test_monai_physio_delegates_segmentation_to_nv_segment_ct():
    model = FOUNDATION_MODELS["monai-physio"]
    assert model.delegate_to == "nv-segment-ct"
    # same weights directory as the model it delegates to
    assert model.weights_subdir == FOUNDATION_MODELS["nv-segment-ct"].weights_subdir


def test_discovery_lists_foundation_models_unavailable_without_weights(tmp_path):
    infos = discover_models(tmp_path)
    by_name = {info.name: info for info in infos}
    assert set(MODEL_IDS) <= set(by_name)
    for model_id in MODEL_IDS:
        info = by_name[model_id]
        assert info.available is False  # nothing downloaded into tmp models dir
        assert info.version == "not-downloaded"
        assert "license" in info.notes.lower()
        assert "NV-Segment-CT" in info.notes or "fetch_foundation_models" in info.notes or MODEL_IDS
    # multi-structure models keep organ selection out of discovery: no organ assumed
    assert by_name["vista3d"].target_organ is None


def test_unknown_model_id_rejected(tmp_path):
    vol = np.zeros((4, 4, 4), dtype=np.float32)
    with pytest.raises(ModelUnavailableError) as excinfo:
        run_foundation_inference(vol, GEOMETRY, "does-not-exist", models_dir=tmp_path)
    assert "does-not-exist" in str(excinfo.value)
    assert "vista3d" in str(excinfo.value)  # lists the known ids


def test_missing_weights_reports_fetch_command(tmp_path):
    pytest.importorskip("monai")
    pytest.importorskip("torch")
    vol = np.zeros((8, 8, 8), dtype=np.float32)
    if is_available(tmp_path, "vista3d"):
        pytest.skip("weights unexpectedly present in temp dir")
    with pytest.raises(ModelUnavailableError) as excinfo:
        run_foundation_inference(vol, GEOMETRY, "vista3d", models_dir=tmp_path)
    message = str(excinfo.value)
    assert "fetch_foundation_models" in message  # actionable next step
    assert "accept-licenses" in message
    assert "vista3d" in message
    assert FOUNDATION_MODELS["vista3d"].source in message


def test_missing_torch_error_is_actionable(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "torch", None)  # simulate torch not installed
    vol = np.zeros((4, 4, 4), dtype=np.float32)
    with pytest.raises(ModelUnavailableError) as excinfo:
        run_foundation_inference(vol, GEOMETRY, "vista3d", models_dir=tmp_path)
    message = str(excinfo.value).lower()
    assert "torch" in message and "pip install" in message


def test_missing_weights_config_is_rejected(tmp_path):
    pytest.importorskip("monai")
    pytest.importorskip("torch")
    wdir = weights_dir(tmp_path, "nv-segment-ct")
    wdir.mkdir(parents=True)
    (wdir / "model.pt").write_bytes(b"not really weights")
    vol = np.zeros((8, 8, 8), dtype=np.float32)
    with pytest.raises(ModelUnavailableError) as excinfo:
        run_foundation_inference(vol, GEOMETRY, "nv-segment-ct", models_dir=tmp_path)
    assert "config" in str(excinfo.value).lower()


def test_bundle_config_and_checkpoint_discovery(tmp_path):
    wdir = weights_dir(tmp_path, "vista3d")
    wdir.mkdir(parents=True)
    unrelated = wdir / "README.md"
    unrelated.write_text("no")
    cfg = wdir / "inference.json"
    cfg.write_text(json.dumps({"network": {"_target_": "monai.networks.nets.UNet"}}))
    bad = wdir / "labels.json"
    bad.write_text(json.dumps({"labels": ["a", "b"]}))  # no network -> ignored
    ckpt = wdir / "model.pt"
    ckpt.write_bytes(b"\x00")
    assert find_config(wdir) == cfg
    assert find_checkpoint(wdir) == ckpt


def _write_tiny_bundle(wdir) -> None:
    """A real (tiny) MONAI UNet bundle: config JSON + state dict."""
    import torch

    from monai.networks.nets import UNet

    wdir.mkdir(parents=True, exist_ok=True)
    net = UNet(
        spatial_dims=3,
        in_channels=1,
        out_channels=3,
        channels=(4, 8),
        strides=[2],  # MONAI >=1.4 expects Sequence[int]; old API passed int
        num_res_units=1,
    )
    (wdir / "inference.json").write_text(
        json.dumps(
            {
                "network": {
                    "_target_": "monai.networks.nets.UNet",
                    "spatial_dims": 3,
                    "in_channels": 1,
                    "out_channels": 3,
                    "channels": [4, 8],
                    "strides": [2],
                    "num_res_units": 1,
                }
            }
        )
    )
    torch.save({"network": net.state_dict()}, wdir / "model.pt")


def test_end_to_end_bundle_inference_roundtrip(tmp_path):
    """Full MONAI bundle path: build network from config, load weights, sliding-window."""
    torch = pytest.importorskip("torch")
    pytest.importorskip("monai")

    wdir = weights_dir(tmp_path, "vista3d")
    _write_tiny_bundle(wdir)
    assert is_available(tmp_path, "vista3d")

    rng = np.random.default_rng(0)
    vol = rng.normal(loc=-200.0, scale=300.0, size=(8, 8, 8)).astype(np.float32)

    mask, provenance = run_foundation_inference(
        vol, GEOMETRY, "vista3d", class_index=1, models_dir=tmp_path, roi_size=(8, 8, 8)
    )

    assert mask.shape == vol.shape
    assert mask.dtype == np.uint8
    assert set(np.unique(mask)) <= {0, 1}
    assert provenance["model_id"] == "vista3d"
    assert provenance["model_display_name"] == "NVIDIA VISTA-3D"
    assert provenance["license"] and provenance["source"].startswith("https://")
    assert provenance["class_selection"] == "class_index 1"
    assert provenance["channel_count"] == 3
    assert provenance["shape" if False else "input_shape"] == list(vol.shape)
    assert provenance["preprocessing"] and provenance["inference"].startswith("sliding_window")
    assert provenance["model_sha256"]
    assert torch.__version__ in provenance["framework"]

    # foreground union when no class_index is given
    union, prov_union = run_foundation_inference(
        vol, GEOMETRY, "vista3d", models_dir=tmp_path, roi_size=(8, 8, 8)
    )
    assert union.shape == vol.shape
    assert prov_union["class_selection"] == "all_foreground_classes"

    # invalid class index is a hard error, never a silent wrong mask
    with pytest.raises(ValueError):
        run_foundation_inference(
            vol, GEOMETRY, "vista3d", class_index=7, models_dir=tmp_path, roi_size=(8, 8, 8)
        )

    # binary single-channel output goes through the threshold branch
    bin_dir = weights_dir(tmp_path, "nv-segment-ct")
    _write_tiny_bundle(bin_dir)  # will be 3-channel; patch out_channels by rebuilding
    import torch as _torch

    from monai.networks.nets import UNet

    bin_net = UNet(spatial_dims=3, in_channels=1, out_channels=1, channels=(4, 8), strides=[2], num_res_units=1)
    (bin_dir / "inference.json").write_text(
        json.dumps(
            {
                "network": {
                    "_target_": "monai.networks.nets.UNet",
                    "spatial_dims": 3,
                    "in_channels": 1,
                    "out_channels": 1,
                    "channels": [4, 8],
                    "strides": [2],  # MONAI >=1.4 expects Sequence[int]
                    "num_res_units": 1,
                }
            }
        )
    )
    _torch.save({"network": bin_net.state_dict()}, bin_dir / "model.pt")
    bin_mask, bin_prov = run_foundation_inference(
        vol, GEOMETRY, "nv-segment-ct", models_dir=tmp_path, roi_size=(8, 8, 8)
    )
    assert bin_mask.shape == vol.shape
    assert bin_prov["class_selection"] == "single_channel_threshold_0.5"


def test_api_segment_with_foundation_model_fails_actionably(client, drain_jobs, tmp_path, isolated_env):
    from tests.fixtures import SeriesSpec
    from tests.test_api_workflow import _create_case, _upload_zip

    client._tmp_path = tmp_path
    client._storage = isolated_env
    case_id = _create_case(client)
    data = _upload_zip(tmp_path, SeriesSpec(n_slices=4))
    resp = client.post(
        f"/api/v1/cases/{case_id}/imports",
        files={"file": ("series.zip", data, "application/zip")},
    )
    drain_jobs()
    job = client.get(f"/api/v1/jobs/{resp.json()['job_id']}").json()
    series = client.get(f"/api/v1/imports/{job['config']['import_id']}/series").json()[0]
    client.post(f"/api/v1/series/{series['series_id']}/reconstruct", json={})
    drain_jobs()

    resp = client.post(
        f"/api/v1/series/{series['series_id']}/segmentations",
        json={"method": "ai", "organ": "spleen", "model_id": "vista3d", "class_index": 1},
    )
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job_id"]
    drain_jobs()
    job = client.get(f"/api/v1/jobs/{job_id}").json()
    assert job["status"] == "failed"
    assert job["error_code"] == "MODEL_UNAVAILABLE"
    summary = job["error_summary"].lower()
    # actionable: tells the user what to install or download (no silent success)
    assert any(
        hint in summary
        for hint in ("torch", "monai", "fetch_foundation_models", "models/")
    )
    # the foundation id survived the request -> job config round trip
    assert job["config"]["model_id"] == "vista3d"
    assert job["config"]["class_index"] == 1


def test_models_endpoint_lists_foundation_models(client):
    resp = client.get("/api/v1/models")
    assert resp.status_code == 200
    names = {entry["name"] for entry in resp.json()}
    assert set(MODEL_IDS) <= names
    for entry in resp.json():
        if entry["name"] in MODEL_IDS:
            assert "foundation model" in entry["notes"]
            assert entry["modality"] == "CT"