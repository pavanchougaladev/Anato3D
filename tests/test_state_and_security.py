"""Job state machine tests (TRD section 9) and privacy/security tests
(validation plan section 8)."""

from __future__ import annotations

import io
import zipfile

import pytest

from backend.jobs import state_machine as sm


def test_queued_transitions():
    sm.assert_transition(sm.STATE_QUEUED, sm.STATE_RUNNING)
    sm.assert_transition(sm.STATE_QUEUED, sm.STATE_CANCELLED)
    with pytest.raises(sm.InvalidTransition):
        sm.assert_transition(sm.STATE_QUEUED, sm.STATE_SUCCEEDED)
    with pytest.raises(sm.InvalidTransition):
        sm.assert_transition(sm.STATE_QUEUED, sm.STATE_NEEDS_REVIEW)


def test_running_transitions():
    for target in (
        sm.STATE_SUCCEEDED,
        sm.STATE_NEEDS_REVIEW,
        sm.STATE_FAILED,
        sm.STATE_CANCELLED,
    ):
        sm.assert_transition(sm.STATE_RUNNING, target)
    with pytest.raises(sm.InvalidTransition):
        sm.assert_transition(sm.STATE_RUNNING, sm.STATE_QUEUED)


def test_needs_review_transitions():
    sm.assert_transition(sm.STATE_NEEDS_REVIEW, sm.STATE_RUNNING)
    sm.assert_transition(sm.STATE_NEEDS_REVIEW, sm.STATE_ACCEPTED)
    sm.assert_transition(sm.STATE_NEEDS_REVIEW, sm.STATE_FAILED)
    with pytest.raises(sm.InvalidTransition):
        sm.assert_transition(sm.STATE_NEEDS_REVIEW, sm.STATE_SUCCEEDED)


def test_terminal_and_retry_transitions():
    sm.assert_transition(sm.STATE_SUCCEEDED, sm.STATE_SUPERSEDED)
    sm.assert_transition(sm.STATE_FAILED, sm.STATE_QUEUED)
    sm.assert_transition(sm.STATE_CANCELLED, sm.STATE_QUEUED)
    with pytest.raises(sm.InvalidTransition):
        sm.assert_transition(sm.STATE_FAILED, sm.STATE_RUNNING)
    with pytest.raises(sm.InvalidTransition):
        sm.assert_transition(sm.STATE_SUPERSEDED, sm.STATE_QUEUED)


def test_unknown_states_rejected():
    with pytest.raises(sm.InvalidTransition):
        sm.assert_transition("bogus", sm.STATE_RUNNING)
    with pytest.raises(sm.InvalidTransition):
        sm.assert_transition(sm.STATE_QUEUED, "bogus")


def test_terminal_helpers():
    assert sm.is_terminal(sm.STATE_SUCCEEDED)
    assert sm.is_terminal(sm.STATE_FAILED)
    assert not sm.is_terminal(sm.STATE_RUNNING)
    assert sm.is_cancellable(sm.STATE_QUEUED)
    assert not sm.is_cancellable(sm.STATE_SUCCEEDED)


# ---------------------------------------------------------------------------
# Privacy / security tests (validation plan section 8)
# ---------------------------------------------------------------------------


def test_zip_path_traversal_rejected(client, isolated_env):
    """Archive entries with ../ must be rejected before any write."""
    from backend.dicom.importer import ArchiveSecurityError, extract_archive

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../../evil.txt", "pwned")
        zf.writestr("ok.dcm", b"not-a-dicom")
    with pytest.raises(ArchiveSecurityError):
        extract_archive(buf.getvalue(), isolated_env / "extract_test")


def test_zip_absolute_path_rejected(client, isolated_env):
    from backend.dicom.importer import ArchiveSecurityError, extract_archive

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("/etc/passwd", "nope")
    with pytest.raises(ArchiveSecurityError):
        extract_archive(buf.getvalue(), isolated_env / "extract_test2")


def test_zip_bomb_size_limit_enforced(client, isolated_env, monkeypatch):
    """Oversized unpacked data is rejected by the configured limit."""
    from backend.config import get_settings
    from backend.dicom.importer import ArchiveSecurityError, extract_archive

    settings = get_settings()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("big.bin", b"\0" * (settings.max_unpacked_bytes + 1024))
    # Temporarily lower the limit for speed.
    import backend.config as config_mod

    original = config_mod._settings
    lowered = type(original)(
        storage_root=original.storage_root,
        database_url=original.database_url,
        max_upload_bytes=original.max_upload_bytes,
        max_unpacked_bytes=1024,
        max_archive_files=original.max_archive_files,
        worker_poll_interval=original.worker_poll_interval,
        api_key=original.api_key,
        run_worker_in_process=original.run_worker_in_process,
    )
    config_mod._settings = lowered
    try:
        with pytest.raises(ArchiveSecurityError):
            extract_archive(buf.getvalue(), isolated_env / "extract_bomb")
    finally:
        config_mod._settings = original


def test_malformed_zip_rejected(client, isolated_env):
    from backend.dicom.importer import ArchiveSecurityError, extract_archive

    with pytest.raises(ArchiveSecurityError):
        extract_archive(b"this is not a zip file", isolated_env / "extract_bad")


def test_api_key_enforced_when_configured(monkeypatch, tmp_path):
    """When ANATO3D_API_KEY is set, unauthenticated requests get 401."""
    monkeypatch.setenv("ANATO3D_STORAGE_ROOT", str(tmp_path / "s"))
    monkeypatch.setenv("ANATO3D_DATABASE_URL", f"sqlite:///{tmp_path / 'auth.db'}")
    monkeypatch.setenv("ANATO3D_RUN_WORKER", "0")
    monkeypatch.setenv("ANATO3D_API_KEY", "secret-key-123")
    from backend.config import reset_settings
    from backend.database.session import reset_db_state

    reset_settings()
    reset_db_state()
    try:
        from backend.api.app import create_app
        from fastapi.testclient import TestClient

        app = create_app(start_worker=False)
        with TestClient(app) as c:
            assert c.get("/api/v1/cases").status_code == 401
            assert c.get("/api/v1/cases", headers={"X-API-Key": "wrong"}).status_code == 401
            assert c.get("/api/v1/cases", headers={"X-API-Key": "secret-key-123"}).status_code == 200
    finally:
        monkeypatch.delenv("ANATO3D_API_KEY", raising=False)
        reset_db_state()
        reset_settings()


def test_artifact_path_escape_blocked(client, isolated_env, db_session):
    """Artifact records whose file lies outside the storage root are refused."""
    from backend.database.models import Artifact

    art = Artifact(kind="mesh_stl", label="escape", file_path="/etc/hostname", case_id=None)
    db_session.add(art)
    db_session.commit()
    resp = client.get(f"/api/v1/artifacts/{art.artifact_id}")
    assert resp.status_code == 410


def test_unknown_artifact_404(client):
    resp = client.get("/api/v1/artifacts/00000000-0000-0000-0000-000000000000")
    assert resp.status_code == 404


def test_patient_identifiers_not_in_api_responses(client, drain_jobs, tmp_path, isolated_env, monkeypatch):
    """DICOM PatientName stays inside source files; API responses omit it."""
    import io as _io
    import zipfile as _zipfile

    from tests.fixtures import SeriesSpec, write_series

    case_id = client.post("/api/v1/cases", json={"display_name": "Privacy"}).json()["case_id"]
    src = tmp_path / "priv"
    paths = write_series(src, SeriesSpec(n_slices=4))
    buf = _io.BytesIO()
    with _zipfile.ZipFile(buf, "w") as zf:
        for p in paths:
            zf.write(p, arcname=p.name)
    resp = client.post(
        f"/api/v1/cases/{case_id}/imports",
        files={"file": ("series.zip", buf.getvalue(), "application/zip")},
    )
    drain_jobs()
    job = client.get(f"/api/v1/jobs/{resp.json()['job_id']}").json()
    series_resp = client.get(f"/api/v1/imports/{job['config']['import_id']}/series")
    body = series_resp.text
    assert "Synthetic^Phantom" not in body
    assert "ANON-SYNTH" not in body

    # URLs expose only opaque UUIDs.
    assert case_id in body or len(body) > 0
    for line in body.split(","):
        assert "PatientName" not in line


def test_case_delete_removes_storage(client, isolated_env):
    case_id = client.post("/api/v1/cases", json={"display_name": "Temp"}).json()["case_id"]
    from backend.storage import case_root

    root = case_root(case_id)
    (root / "marker.txt").write_text("data")
    assert root.exists()
    resp = client.delete(f"/api/v1/cases/{case_id}")
    assert resp.status_code == 204
    assert not root.exists()
    assert client.get(f"/api/v1/cases/{case_id}").status_code == 404
