"""Application configuration for Anato3D.

All runtime knobs come from environment variables so that the API, the worker
and tests can run with isolated storage roots and databases.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PIPELINE_VERSION = "anato3d-pipeline-1.0.0"

# Upload / archive safety limits (TRD sections 3 and 10).
DEFAULT_MAX_UPLOAD_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB
DEFAULT_MAX_UNPACKED_BYTES = 8 * 1024 * 1024 * 1024  # 8 GiB
DEFAULT_MAX_ARCHIVE_FILES = 20000

# Job execution.
DEFAULT_POLL_INTERVAL_SECONDS = 0.25


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return float(raw)


@dataclass(frozen=True)
class Settings:
    """Runtime settings resolved from the environment."""

    storage_root: Path
    database_url: str
    max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES
    max_unpacked_bytes: int = DEFAULT_MAX_UNPACKED_BYTES
    max_archive_files: int = DEFAULT_MAX_ARCHIVE_FILES
    worker_poll_interval: float = DEFAULT_POLL_INTERVAL_SECONDS
    # When set, every /api/v1 request must send `X-API-Key` (TRD section 10).
    api_key: str | None = None
    # Local prototype runs the worker in a background thread unless disabled.
    run_worker_in_process: bool = True

    @classmethod
    def from_env(cls) -> "Settings":
        root = Path(os.environ.get("ANATO3D_STORAGE_ROOT", "data/storage"))
        db_url = os.environ.get("ANATO3D_DATABASE_URL", "sqlite:///data/anato3d.db")
        api_key = os.environ.get("ANATO3D_API_KEY") or None
        run_worker = os.environ.get("ANATO3D_RUN_WORKER", "1") not in ("0", "false", "False")
        return cls(
            storage_root=root.expanduser().resolve(),
            database_url=db_url,
            max_upload_bytes=_env_int("ANATO3D_MAX_UPLOAD_BYTES", DEFAULT_MAX_UPLOAD_BYTES),
            max_unpacked_bytes=_env_int("ANATO3D_MAX_UNPACKED_BYTES", DEFAULT_MAX_UNPACKED_BYTES),
            max_archive_files=_env_int("ANATO3D_MAX_ARCHIVE_FILES", DEFAULT_MAX_ARCHIVE_FILES),
            worker_poll_interval=_env_float(
                "ANATO3D_WORKER_POLL_INTERVAL", DEFAULT_POLL_INTERVAL_SECONDS
            ),
            api_key=api_key,
            run_worker_in_process=run_worker,
        )

    def ensure_directories(self) -> None:
        self.storage_root.mkdir(parents=True, exist_ok=True)


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings.from_env()
    return _settings


def reset_settings() -> None:
    """Drop the cached settings; used by tests that mutate the environment."""
    global _settings
    _settings = None
