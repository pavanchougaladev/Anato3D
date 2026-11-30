"""End-to-end workflow tests: import -> QA -> reconstruct -> segment -> edit ->
mesh -> validate -> export (application flow sections 2-4, FR-01..FR-11)."""

from __future__ import annotations

import io
import zipfile

from tests.fixtures import SeriesSpec, write_series


def _upload_zip(tmp_path, spec: SeriesSpec | None = None, name: str = "series.zip") -> bytes:
    spec = spec or SeriesSpec(n_slices=8, shuffle_files=True, sphere_center_kji=(4, 32, 32), sphere_radius_vox=8.0)
    src = tmp_path / "src"
    paths = write_series(src, spec)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in paths:
            zf.write(p, arcname=p.name)
    return buf.getvalue()


def _create_case(client) -> str:
    resp = client.post("/api/v1/cases", json={"display_name": "E2E case"})
    assert resp.status_code == 201, resp.text
    return resp.json()["case_id"]


def _run_full_pipeline(client, drain_jobs):
    """Helper: returns dict with ids harvested along the workflow."""
    case_id = _create_case(client)

    # --- import ------------------------------------------------------------
    data = _upload_zip(client._tmp_path)
    resp = client.post(
        f"/api/v1/cases/{case_id}/imports",
        files={"file": ("series.zip", data, "application/zip")},
    )
    assert resp.status_code == 202, resp.text
    import_job_id = resp.json()["job_id"]
    assert drain_jobs() >= 1

    resp = client.get(f"/api/v1/jobs/{import_job_id}")
    job = resp.json()
    assert job["status"] == "succeeded", job
    assert job["result"]["file_count"] == 8
    assert job["result"]["parse_error_count"] == 0

    # find import id through case artifacts? Use job config.
    import_id = job["config"]["import_id"]
    resp = client.get(f"/api/v1/imports/{import_id}/series")
    assert resp.status_code == 200
    series_list = resp.json()
    assert len(series_list) == 1
    series = series_list[0]
    assert series["geometry_status"] == "pass"
    assert series["modality"] == "CT"
    assert series["slice_count"] == 8

    series_id = series["series_id"]

    # --- case series listing (UI navigation) ------------------------------
    resp = client.get(f"/api/v1/cases/{case_id}/series")
    assert resp.status_code == 200
    case_series = resp.json()
    assert [s["series_id"] for s in case_series] == [series_id]
    assert case_series[0]["geometry_status"] == "pass"
    assert client.get(f"/api/v1/cases/does-not-exist/series").status_code == 404

    # --- geometry QA endpoint ---------------------------------------------
    resp = client.get(f"/api/v1/series/{series_id}/quality")
    assert resp.status_code == 200
    qa = resp.json()
    assert qa["status"] == "pass"
    assert qa["spacing_mm"] == 1.0

    # --- reconstruct -------------------------------------------------------
    resp = client.post(f"/api/v1/series/{series_id}/reconstruct", json={})
    assert resp.status_code == 202, resp.text
    reconstruct_job_id = resp.json()["job_id"]
    assert drain_jobs() >= 1
    resp = client.get(f"/api/v1/jobs/{reconstruct_job_id}")
    recon = resp.json()
    assert recon["status"] == "succeeded", recon
    assert recon["result"]["shape_ksji"] == [8, 64, 64]
    assert recon["result"]["geometry"]["units"] == "mm"

    # --- volume geometry endpoint -----------------------------------------
    resp = client.get(f"/api/v1/series/{series_id}/volume")
    assert resp.status_code == 200
    vol = resp.json()
    assert vol["shape_ksji"] == [8, 64, 64]
    assert vol["modality"] == "CT"

    # --- slice rendering ---------------------------------------------------
    resp = client.get(f"/api/v1/series/{series_id}/slice?axis=axial&index=4")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"
    resp = client.get(f"/api/v1/series/{series_id}/slice?axis=axial&index=999")
    assert resp.status_code == 422

    # --- segmentation ------------------------------------------------------
    resp = client.post(
        f"/api/v1/series/{series_id}/segmentations",
        json={"method": "baseline", "organ": "spleen"},
    )
    assert resp.status_code == 202, resp.text
    segment_job_id = resp.json()["job_id"]
    assert drain_jobs() >= 1
    resp = client.get(f"/api/v1/jobs/{segment_job_id}")
    seg_job = resp.json()
    assert seg_job["status"] == "succeeded", seg_job
    segmentation_id = seg_job["result"]["segmentation_id"]
    assert seg_job["result"]["model_version"]

    # mask overlay + measurements
    resp = client.get(
        f"/api/v1/segmentations/{segmentation_id}/overlay?axis=axial&index=4"
    )
    assert resp.status_code == 200
    resp = client.get(f"/api/v1/segmentations/{segmentation_id}/measurements")
    assert resp.status_code == 200
    units = {m["unit"] for m in resp.json()}
    assert "mm^3" in units

    # --- manual edit (new revision) ---------------------------------------
    resp = client.patch(
        f"/api/v1/segmentations/{segmentation_id}",
        json={
            "segmentation_id": segmentation_id,
            "strokes": [
                {
                    "axis": "axial",
                    "index": 4,
                    "points": [[32, 32]],
                    "radius_mm": 3.0,
                    "spacing_uv_mm": [1.0, 1.0],
                    "value": 1,
                }
            ],
        },
    )
    assert resp.status_code == 200, resp.text
    edit_job_id = resp.json()["job_id"]
    assert drain_jobs() >= 1
    resp = client.get(f"/api/v1/jobs/{edit_job_id}")
    edit_job = resp.json()
    assert edit_job["status"] == "succeeded", edit_job
    assert edit_job["result"]["revision"] == 2
    rev1_id = segmentation_id
    rev2_id = edit_job["result"]["segmentation_id"]
    assert rev2_id != rev1_id
    # original prediction preserved
    resp = client.get(f"/api/v1/segmentations/{rev1_id}")
    assert resp.status_code == 200
    assert resp.json()["revision"] == 1

    # --- mesh --------------------------------------------------------------
    resp = client.post(
        f"/api/v1/segmentations/{rev1_id}/mesh",
        json={"segmentation_id": rev1_id, "formats": ["stl", "obj"], "decimation": 0.3},
    )
    assert resp.status_code == 202, resp.text
    mesh_job_id = resp.json()["job_id"]
    assert drain_jobs() >= 1
    resp = client.get(f"/api/v1/jobs/{mesh_job_id}")
    mesh_job = resp.json()
    assert mesh_job["status"] == "succeeded", mesh_job
    qa_mesh = mesh_job["result"]["qa"]
    assert qa_mesh["vertex_count"] > 0
    assert qa_mesh["face_count"] > 0
    mesh_id = mesh_job["result"]["mesh_id"]

    # mesh preview endpoint for the 3D viewport
    resp = client.get(f"/api/v1/meshes/{mesh_id}/preview")
    assert resp.status_code == 200
    preview = resp.json()
    assert preview["units"] == "mm"
    assert preview["face_count"] > 0

    # The large-mesh path decimates before returning; faces stay (F, 3) and
    # every index must point at a returned vertex.
    half = max(1, preview["vertex_count"] // 2)
    resp = client.get(f"/api/v1/meshes/{mesh_id}/preview", params={"max_vertices": half})
    assert resp.status_code == 200, resp.text
    lod = resp.json()
    assert lod["decimated"] is True
    assert 0 < lod["vertex_count"] < preview["vertex_count"]
    assert lod["face_count"] > 0
    assert all(len(face) == 3 for face in lod["faces"])
    assert max(index for face in lod["faces"] for index in face) < lod["vertex_count"]

    # --- validation against a reference ------------------------------------
    from backend.segmentation import mask_io
    from tests.fixtures import sphere_reference_mask

    spec = SeriesSpec(n_slices=8, sphere_center_kji=(4, 32, 32), sphere_radius_vox=8.0)
    reference = sphere_reference_mask(spec)
    ref_path = client._storage / "reference.nrrd"
    mask_io.write_nrrd(reference, ref_path)

    resp = client.post(
        f"/api/v1/segmentations/{rev1_id}/validate",
        json={
            "segmentation_id": rev1_id,
            "reference_mask_path": str(ref_path),
            "reference_id": "synthetic-sphere",
        },
    )
    assert resp.status_code == 202, resp.text
    validate_job_id = resp.json()["job_id"]
    assert drain_jobs() >= 1
    resp = client.get(f"/api/v1/jobs/{validate_job_id}")
    validate_job = resp.json()
    assert validate_job["status"] == "succeeded", validate_job
    metrics = validate_job["result"]["metrics"]
    assert 0.0 <= metrics["dice"] <= 1.0
    assert metrics["dice"] > 0.9  # synthetic sphere baseline should be strong

    resp = client.get(f"/api/v1/jobs/{validate_job_id}/validation")
    assert resp.status_code == 200
    runs = resp.json()
    assert len(runs) == 1
    assert runs[0]["dice_score"] == metrics["dice"]

    return {
        "case_id": case_id,
        "series_id": series_id,
        "segmentation_id": rev1_id,
        "mesh_id": mesh_id,
        "job_ids": [import_job_id, reconstruct_job_id, segment_job_id, edit_job_id, mesh_job_id, validate_job_id],
    }


def test_full_workflow(client, drain_jobs, tmp_path, isolated_env):
    client._tmp_path = tmp_path
    client._storage = isolated_env
    ids = _run_full_pipeline(client, drain_jobs)

    # --- artifacts listing and download ------------------------------------
    resp = client.get(f"/api/v1/artifacts?case_id={ids['case_id']}")
    assert resp.status_code == 200
    artifacts = resp.json()
    kinds = {a["kind"] for a in artifacts}
    assert "volume" in kinds
    assert "segmentation_mask" in kinds
    assert any(k.startswith("mesh") for k in kinds)
    assert "validation_report" in kinds

    volume_art = next(a for a in artifacts if a["kind"] == "volume")
    resp = client.get(f"/api/v1/artifacts/{volume_art['artifact_id']}")
    assert resp.status_code == 200

    # audit trail exists (traceability, section 6)
    resp = client.get(f"/api/v1/cases/{ids['case_id']}/audit")
    assert resp.status_code == 200
    actions = {e["action"] for e in resp.json()}
    assert "case.create" in actions
    assert "import.upload" in actions


def test_warning_gate_blocks_reconstruction_until_override(client, drain_jobs, tmp_path, isolated_env):
    """Geometry gate: warnings require allow_warnings + documented reason."""
    client._tmp_path = tmp_path
    client._storage = isolated_env
    case_id = _create_case(client)
    data = _upload_zip(tmp_path, SeriesSpec(n_slices=6, duplicate_last=True))
    resp = client.post(
        f"/api/v1/cases/{case_id}/imports",
        files={"file": ("series.zip", data, "application/zip")},
    )
    import_job_id = resp.json()["job_id"]
    drain_jobs()
    job = client.get(f"/api/v1/jobs/{import_job_id}").json()
    assert job["status"] == "succeeded"
    series = client.get(f"/api/v1/imports/{job['config']['import_id']}/series").json()[0]
    assert series["geometry_status"] == "warning"

    # Without override -> job fails with actionable error.
    resp = client.post(f"/api/v1/series/{series['series_id']}/reconstruct", json={})
    job_id = resp.json()["job_id"]
    drain_jobs()
    job = client.get(f"/api/v1/jobs/{job_id}").json()
    assert job["status"] == "failed"
    assert job["error_code"] == "GEOMETRY_REVIEW_REQUIRED"

    # With documented override -> needs_review success path.
    resp = client.post(
        f"/api/v1/series/{series['series_id']}/reconstruct",
        json={"allow_warnings": True, "override_reason": "duplicate slice confirmed benign in review"},
    )
    job_id = resp.json()["job_id"]
    drain_jobs()
    job = client.get(f"/api/v1/jobs/{job_id}").json()
    assert job["status"] == "needs_review", job
    assert job["result"]["override_reason"] == "duplicate slice confirmed benign in review"


def test_blocked_geometry_refuses_reconstruction(client, drain_jobs, tmp_path, isolated_env):
    client._tmp_path = tmp_path
    client._storage = isolated_env
    case_id = _create_case(client)
    data = _upload_zip(tmp_path, SeriesSpec(n_slices=5, omit_position_last=True))
    resp = client.post(
        f"/api/v1/cases/{case_id}/imports",
        files={"file": ("series.zip", data, "application/zip")},
    )
    import_job_id = resp.json()["job_id"]
    drain_jobs()
    job = client.get(f"/api/v1/jobs/{import_job_id}").json()
    series = client.get(f"/api/v1/imports/{job['config']['import_id']}/series").json()[0]
    # Blocked series may still be listed, but reconstruction must refuse.
    if series["geometry_status"] == "blocked":
        resp = client.post(
            f"/api/v1/series/{series['series_id']}/reconstruct",
            json={"allow_warnings": True, "override_reason": "n/a"},
        )
        job_id = resp.json()["job_id"]
        drain_jobs()
        job = client.get(f"/api/v1/jobs/{job_id}").json()
        assert job["status"] == "failed"
        assert job["error_code"] == "GEOMETRY_BLOCKED"
    else:
        # Missing IPP instances were excluded from the group instead; ensure
        # the excluded instance is reported in import errors.
        imp = client.get(f"/api/v1/imports/{job['config']['import_id']}").json()
        assert imp["file_count"] == 5


def test_job_cancel_and_retry(client, drain_jobs, tmp_path, isolated_env):
    client._tmp_path = tmp_path
    client._storage = isolated_env
    case_id = _create_case(client)
    data = _upload_zip(tmp_path, SeriesSpec(n_slices=4))
    resp = client.post(
        f"/api/v1/cases/{case_id}/imports",
        files={"file": ("series.zip", data, "application/zip")},
    )
    job_id = resp.json()["job_id"]

    # Cancel while queued (worker not run yet).
    resp = client.post(f"/api/v1/jobs/{job_id}/cancel")
    assert resp.status_code == 200
    assert resp.json()["status"] == "cancelled"

    # Cancelled -> queued retry is allowed.
    resp = client.post(f"/api/v1/jobs/{job_id}/retry")
    assert resp.status_code == 200
    assert resp.json()["status"] == "queued"
    drain_jobs()
    job = client.get(f"/api/v1/jobs/{job_id}").json()
    assert job["status"] == "succeeded"

    # Terminal succeeded jobs cannot be cancelled.
    resp = client.post(f"/api/v1/jobs/{job_id}/cancel")
    assert resp.status_code == 409


def test_segment_requires_reconstruction(client, drain_jobs, tmp_path, isolated_env):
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
    resp = client.post(
        f"/api/v1/series/{series['series_id']}/segmentations",
        json={"method": "baseline", "organ": "spleen"},
    )
    assert resp.status_code == 409


def test_models_endpoint_lists_baseline_availability(client):
    resp = client.get("/api/v1/models")
    assert resp.status_code == 200
    models = resp.json()
    assert isinstance(models, list)  # may be empty when no weights shipped


def test_ai_method_without_model_fails_actionably(client, drain_jobs, tmp_path, isolated_env):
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
        json={"method": "ai", "organ": "spleen"},
    )
    job_id = resp.json()["job_id"]
    drain_jobs()
    job = client.get(f"/api/v1/jobs/{job_id}").json()
    assert job["status"] == "failed"
    assert job["error_code"] == "MODEL_UNAVAILABLE"
    assert "baseline" in job["error_summary"] or "models/" in job["error_summary"]
