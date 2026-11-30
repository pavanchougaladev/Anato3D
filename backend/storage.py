"""Artifact storage layout (05_Backend_Database_Schema.docx section 5).

<storage-root>/
  cases/<case_uuid>/
    source/<import_uuid>/            # immutable source DICOM files
    volumes/<volume_uuid>/           # reconstructed volume + geometry sidecar
    segmentations/<segmentation_uuid>/  # mask.nrrd + metadata.json
    meshes/<mesh_uuid>/              # model.stl / model.obj + metadata.json
    reports/<job_uuid>/              # geometry_qa.json, validation_report.json

All paths are derived from internal UUIDs; client-provided paths are never
trusted (section 6).
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from pathlib import Path
from typing import Any

from backend.config import get_settings

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def safe_filename(name: str, max_len: int = 128) -> str:
    """Sanitize an uploaded filename; never allow path components."""
    base = Path(name.replace("\\", "/")).name
    cleaned = _SAFE_NAME.sub("_", base).strip("._") or "file"
    return cleaned[:max_len]


def new_id() -> str:
    return str(uuid.uuid4())


def case_root(case_id: str) -> Path:
    root = get_settings().storage_root / "cases" / case_id
    root.mkdir(parents=True, exist_ok=True)
    return root


def source_dir(case_id: str, import_id: str) -> Path:
    p = case_root(case_id) / "source" / import_id
    p.mkdir(parents=True, exist_ok=True)
    return p


def volume_dir(case_id: str, volume_id: str) -> Path:
    p = case_root(case_id) / "volumes" / volume_id
    p.mkdir(parents=True, exist_ok=True)
    return p


def segmentation_dir(case_id: str, segmentation_id: str) -> Path:
    p = case_root(case_id) / "segmentations" / segmentation_id
    p.mkdir(parents=True, exist_ok=True)
    return p


def mesh_dir(case_id: str, mesh_id: str) -> Path:
    p = case_root(case_id) / "meshes" / mesh_id
    p.mkdir(parents=True, exist_ok=True)
    return p


def report_dir(case_id: str, job_id: str) -> Path:
    p = case_root(case_id) / "reports" / job_id
    p.mkdir(parents=True, exist_ok=True)
    return p


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True, default=str), encoding="utf-8")


def read_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def is_within(root: Path, candidate: Path) -> bool:
    """True when candidate resolves inside root (path traversal guard)."""
    try:
        root_r = root.resolve()
        cand_r = candidate.resolve()
    except OSError:  # pragma: no cover - unresolvable paths
        return False
    return root_r == cand_r or root_r in cand_r.parents
