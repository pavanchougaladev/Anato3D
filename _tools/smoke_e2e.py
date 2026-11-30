"""End-to-end smoke test against a running Anato3D server (default :8000).

Mirrors the exact frontend flow: create case -> upload sample zip -> import
job -> series/QA -> reconstruct -> slice PNG -> segment -> overlay PNG -> edit
revision -> mesh -> preview -> self-validation (mask vs itself => Dice 1.0)
-> artifacts -> download.
"""

from __future__ import annotations

import io
import sys
import time
import zipfile
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:8000/api/v1"
SAMPLE_DIR = Path("data/samples/sample_ct")


def wait_job(client: httpx.Client, job_id: str, timeout: float = 120.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"{BASE}/jobs/{job_id}").json()
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.5)
    raise TimeoutError(f"job {job_id} still running after {timeout}s")


def main() -> int:
    files = sorted(SAMPLE_DIR.glob("*.dcm"))
    if not files:
        print("no sample series found; run scripts/make_sample_series.py first")
        return 1

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in files:
            zf.write(p, arcname=p.name)
    payload = buf.getvalue()

    with httpx.Client(timeout=30.0) as client:
        # 1. case
        r = client.post(f"{BASE}/cases", json={"display_name": "Smoke test case"})
        r.raise_for_status()
        case_id = r.json()["case_id"]
        print(f"case: {case_id}")

        # 2. upload + import job
        r = client.post(
            f"{BASE}/cases/{case_id}/imports",
            files={"file": ("sample_ct.zip", payload, "application/zip")},
        )
        r.raise_for_status()
        job = wait_job(client, r.json()["job_id"])
        assert job["status"] == "succeeded", job
        import_id = job["config"]["import_id"]
        print(f"import: {job['result']['file_count']} files, "
              f"{job['result']['parse_error_count']} parse errors")

        # 3. series via BOTH endpoints (imports/... and cases/.../series)
        series_list = client.get(f"{BASE}/imports/{import_id}/series").json()
        case_series = client.get(f"{BASE}/cases/{case_id}/series").json()
        assert [s["series_id"] for s in series_list] == [s["series_id"] for s in case_series]
        series_id = series_list[0]["series_id"]
        qa = client.get(f"{BASE}/series/{series_id}/quality").json()
        print(f"series: {series_id[:8]}… geometry={qa['status']} "
              f"spacing={qa.get('spacing_mm')}mm slices={qa.get('slice_count')}")
        assert qa["status"] == "pass", qa

        # 4. reconstruct
        r = client.post(f"{BASE}/series/{series_id}/reconstruct", json={})
        r.raise_for_status()
        job = wait_job(client, r.json()["job_id"])
        assert job["status"] == "succeeded", job
        shape = job["result"]["shape_ksji"]
        print(f"reconstruct: shape={shape} origin={job['result']['geometry']['origin_xyz_mm']}")

        # 5. volume + slice PNGs for all three planes
        vol = client.get(f"{BASE}/series/{series_id}/volume").json()
        assert vol["shape_ksji"] == shape
        for axis in ("axial", "coronal", "sagittal"):
            idx = shape[["axial", "coronal", "sagittal"].index(axis)] // 2
            r = client.get(f"{BASE}/series/{series_id}/slice",
                           params={"axis": axis, "index": idx})
            assert r.status_code == 200 and r.headers["content-type"] == "image/png", r.text
        print("slices: axial/coronal/sagittal PNGs ok")

        # presets endpoint (viewer)
        presets = client.get(f"{BASE}/series/{series_id}/presets").json()
        assert presets["presets"], presets
        print(f"presets: {presets['modality']} -> {[p['name'] for p in presets['presets']]}")

        # 6. segment (baseline spleen)
        r = client.post(f"{BASE}/series/{series_id}/segmentations",
                        json={"method": "baseline", "organ": "spleen"})
        r.raise_for_status()
        job = wait_job(client, r.json()["job_id"])
        assert job["status"] == "succeeded", job
        seg_id = job["result"]["segmentation_id"]
        print(f"segment: {seg_id[:8]}… voxels={job['result']['voxel_count']} "
              f"vol={job['result']['volume_mm3']:.1f}mm³")
        assert job["result"]["voxel_count"] > 0

        # 7. overlay PNG
        r = client.get(f"{BASE}/segmentations/{seg_id}/overlay",
                       params={"axis": "axial", "index": shape[0] // 2})
        assert r.status_code == 200 and r.headers["content-type"] == "image/png"
        print("overlay: png ok")

        # 8. manual edit -> new revision (paint 5x5 block at slice center)
        mid_j, mid_i = shape[1] // 2, shape[2] // 2
        strokes = [{
            "axis": "axial", "index": shape[0] // 2,
            "points": [[float(mid_j), float(mid_i)]],
            "radius_mm": 6.0, "spacing_uv_mm": [1.0, 1.0], "value": 1,
        }]
        r = client.patch(f"{BASE}/segmentations/{seg_id}",
                         json={"segmentation_id": seg_id, "strokes": strokes})
        r.raise_for_status()
        job = wait_job(client, r.json()["job_id"])
        assert job["status"] == "succeeded", job
        assert job["result"]["revision"] == 2
        rev2_id = job["result"]["segmentation_id"]
        print(f"edit: revision {job['result']['revision']} created, "
              f"original preserved ({seg_id[:8]}… still listed)")

        segs = client.get(f"{BASE}/series/{series_id}/segmentations").json()
        assert len(segs) == 2
        meas = client.get(f"{BASE}/segmentations/{rev2_id}/measurements").json()
        print(f"measurements: {[m['measurement_name'] for m in meas]}")

        # 9. mesh from edited revision
        r = client.post(f"{BASE}/segmentations/{rev2_id}/mesh",
                        json={"segmentation_id": rev2_id, "formats": ["stl", "obj"],
                              "smoothing_iterations": 1, "decimation": 0.5})
        r.raise_for_status()
        job = wait_job(client, r.json()["job_id"])
        assert job["status"] == "succeeded", job
        mesh_id = job["result"]["mesh_id"]
        qa_mesh = job["result"]["qa"]
        print(f"mesh: {qa_mesh['vertex_count']}V/{qa_mesh['face_count']}F "
              f"watertight={qa_mesh['watertight']} vol={qa_mesh['volume_mm3']:.1f}mm³")

        # 10. viewer preview
        preview = client.get(f"{BASE}/meshes/{mesh_id}/preview").json()
        assert preview["vertex_count"] > 0 and len(preview["faces"]) > 0
        print(f"preview: {preview['vertex_count']}V decimated={preview['decimated']} "
              f"convention={preview['coordinate_convention']}")

        # 11. self-validation: mask vs itself -> Dice exactly 1.0
        mask_path = client.get(f"{BASE}/segmentations/{rev2_id}").json()["mask_path"]
        import os
        import posixpath
        # mask_path is a *server-side* path: POSIX inside the containerized
        # topology, Windows in native mode. Build the file path the way the
        # server sees it (forward slashes) — os.path.join on Windows would
        # inject a backslash the Linux API/worker would reject.
        nrrd = posixpath.join(mask_path.replace("\\", "/"), "mask.nrrd")
        # Local existence check only when storage is on this host (native mode).
        # In the containerized topology the file lives inside the container;
        # the authoritative check is that the server-side validate job below
        # succeeds and reports Dice == 1.0.
        if os.path.exists(mask_path):
            assert os.path.exists(nrrd), nrrd
        r = client.post(f"{BASE}/segmentations/{rev2_id}/validate",
                        json={"segmentation_id": rev2_id,
                              "reference_mask_path": nrrd,
                              "reference_id": "self"})
        r.raise_for_status()
        job = wait_job(client, r.json()["job_id"])
        assert job["status"] == "succeeded", job
        run = client.get(f"{BASE}/jobs/{job['job_id']}/validation").json()[0]
        print(f"validate(self): dice={run['dice_score']:.3f} iou={run['iou_score']:.3f} "
              f"hd95={run['hd95_mm']}mm asd={run['average_surface_distance_mm']}mm")
        assert run["dice_score"] is not None and abs(run["dice_score"] - 1.0) < 1e-9
        assert run["hd95_mm"] == 0.0

        # 12. artifacts + download
        arts = client.get(f"{BASE}/artifacts", params={"case_id": case_id}).json()
        kinds = sorted({a["kind"] for a in arts})
        print(f"artifacts: {len(arts)} files, kinds={kinds}")
        stl = next(a for a in arts if a["kind"] == "mesh_stl")
        r = client.get(f"{BASE}/artifacts/{stl['artifact_id']}")
        assert r.status_code == 200 and len(r.content) > 84
        print(f"download: mesh_stl {len(r.content)} bytes ok")

        # 13. system info + models + audit
        info = client.get(f"{BASE}/system/info").json()
        models = client.get(f"{BASE}/models").json()
        audit = client.get(f"{BASE}/cases/{case_id}/audit").json()
        print(f"system: pipeline={info['pipeline_version']} models={len(models)} "
              f"audit_events={len(audit)}")

    print("\nSMOKE TEST PASSED — full pipeline ran without errors")
    return 0


if __name__ == "__main__":
    sys.exit(main())
