"""Optional AI inference wrapper (TRD section 6).

Torch may or may not be installed, and no pretrained weights ship with the
prototype. When no usable model is available, callers get an actionable error
instead of a misleading success state (flow: segmentation gate). When a
TorchScript model file is present under the models directory it is loaded
with documented preprocessing and version recording.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import numpy as np

MODEL_ENV = "ANATO3D_MODEL_PATH"


class ModelUnavailableError(Exception):
    """No compatible model is available for the requested inference."""


@dataclass
class ModelInfo:
    """Registered segmentation model."""

    name: str
    version: str
    path: str | None
    input_spacing_mm: list[float] | None
    target_organ: str | None
    modality: str | None
    preprocessing: dict
    available: bool
    notes: str


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def discover_models(models_dir: Path) -> list[ModelInfo]:
    """List model files available for inference (Settings screen source)."""
    import os

    infos: list[ModelInfo] = []
    env_path = os.environ.get(MODEL_ENV)
    candidates: list[Path] = []
    if env_path:
        candidates.append(Path(env_path))
    if models_dir.exists():
        candidates.extend(sorted(models_dir.glob("*.pt")))
        candidates.extend(sorted(models_dir.glob("*.ts")))
        candidates.extend(sorted(models_dir.glob("*.pth")))
    seen: set[str] = set()
    for path in candidates:
        key = str(path.resolve())
        if key in seen:
            continue
        seen.add(key)
        exists = path.exists()
        infos.append(
            ModelInfo(
                name=path.stem,
                version=_file_sha256(path)[:12] if exists else "missing",
                path=str(path) if exists else None,
                input_spacing_mm=[1.0, 1.0, 1.0],
                target_organ=None,
                modality="CT",
                preprocessing={
                    "description": "z-score normalization within body mask; resample to model spacing",
                    "note": "pretrained weights are not bundled; place a TorchScript file under models/",
                },
                available=exists,
                notes="Requires torch at runtime; see docs/architecture.md",
            )
        )
    # Foundation models (NVIDIA VISTA-3D / NV-Segment-CT / MONAI Physio) are
    # always listed with their availability so the UI can offer them even
    # before weights are downloaded.
    from backend.segmentation.foundation import foundation_model_infos

    infos.extend(foundation_model_infos(models_dir))
    return infos


def run_inference(
    volume: np.ndarray,
    geometry: dict,
    model_path: Path,
    *,
    window_hu: tuple[float, float] = (-100.0, 300.0),
) -> tuple[np.ndarray, dict]:
    """Run a TorchScript segmentation model on one volume.

    Returns (mask uint8, provenance dict). Raises ModelUnavailableError when
    torch or the weights cannot be used — never a silent fallback.
    """
    try:
        import torch
    except ImportError as exc:
        raise ModelUnavailableError(
            "torch is not installed; install PyTorch or use the baseline method"
        ) from exc

    if not model_path.exists():
        raise ModelUnavailableError(
            f"model file not found: {model_path}; download weights and place them under models/"
        )

    try:
        module = torch.jit.load(str(model_path), map_location="cpu")
        module.eval()
    except Exception as exc:
        raise ModelUnavailableError(f"failed to load TorchScript model: {exc}") from exc

    data = np.asarray(volume, dtype=np.float32)
    windowed = np.clip(data, float(window_hu[0]), float(window_hu[1]))
    normalized = (windowed - float(window_hu[0])) / max(
        1e-6, float(window_hu[1]) - float(window_hu[0])
    )
    tensor = torch.from_numpy(normalized[None, None, ...])
    with torch.inference_mode():
        output = module(tensor)
    logits = output[0] if isinstance(output, (tuple, list)) else output
    arr = logits.detach().cpu().numpy()
    if arr.ndim == 4:
        arr = arr[0]
    mask = (1 / (1 + np.exp(-arr)) > 0.5).astype(np.uint8) if arr.min() < 0 else (
        arr > 0.5
    ).astype(np.uint8)
    provenance = {
        "model_path": str(model_path),
        "model_sha256": _file_sha256(model_path),
        "input_shape": list(data.shape),
        "window_hu": list(window_hu),
        "normalization": "min-max within window",
        "framework": f"torch {torch.__version__}",
    }
    return mask, provenance
