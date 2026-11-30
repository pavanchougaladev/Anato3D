"""Shared test configuration: isolated storage root + SQLite per test run."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# Make the project root importable regardless of invocation directory.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture()
def isolated_env(tmp_path, monkeypatch):
    """Point settings + DB at a temp directory and reset cached singletons."""
    storage = tmp_path / "storage"
    storage.mkdir()
    monkeypatch.setenv("ANATO3D_STORAGE_ROOT", str(storage))
    monkeypatch.setenv("ANATO3D_DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setenv("ANATO3D_RUN_WORKER", "0")
    from backend.config import reset_settings
    from backend.database.session import reset_db_state

    reset_settings()
    reset_db_state()
    yield storage
    reset_db_state()
    reset_settings()


@pytest.fixture()
def app(isolated_env):
    from backend.api.app import create_app

    return create_app(start_worker=False)


@pytest.fixture()
def client(app):
    from fastapi.testclient import TestClient

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def drain_jobs():
    """Run queued jobs synchronously until none remain."""
    from backend.jobs.worker import process_once

    def _drain(max_jobs: int = 20) -> int:
        count = 0
        while count < max_jobs:
            if not process_once():
                break
            count += 1
        return count

    return _drain


@pytest.fixture()
def db_session(isolated_env):
    from backend.database.session import init_db, session_scope

    init_db()
    with session_scope() as session:
        yield session
