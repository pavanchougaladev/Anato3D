"""Foundation segmentation models: NVIDIA VISTA-3D, NVIDIA NV-Segment-CT and
MONAI Physio (TRD section 6, optional AI path).

Research/education use only — never for diagnosis or clinical use. The three
entries are registered so ``GET /api/v1/models`` shows them, and inference runs
through a MONAI bundle (network config JSON + checkpoint) when weights are
downloaded under ``models/foundation/<id>/`` with
``scripts/fetch_foundation_models.py``.

Availability rule (segmentation gate): torch + monai installed AND weights +
bundle config present, otherwise callers get :class:`ModelUnavailableError`
with an actionable message — never a silent fallback.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from backend.segmentation.inference import ModelInfo, ModelUnavailableError

logger = logging.getLogger(__name__)

MODEL_IDS = ("vista3d", "nv-segment-ct", "monai-physio")
_CHECKPOINT_SUFFIXES = (".pt", ".pth", ".ckpt")
_FETCH_COMMAND = "python scripts/fetch_foundation_models.py --model {model_id} --accept-licenses"


@dataclass(frozen=True)
class FoundationModel:
    """Provenance + storage location for one foundation model."""

    id: str
    display_name: str
    provider: str
    source: str
    license: str
    modality: str
    task: str
    hf_repo: str | None
    weights_subdir: str
    delegate_to: str | None = None
    notes: str = ""


FOUNDATION_MODELS: dict[str, FoundationModel] = {
    "vista3d": FoundationModel(
        id="vista3d",
        display_name="NVIDIA VISTA-3D",
        provider="NVIDIA / Project MONAI",
        source="https://github.com/Project-MONAI/VISTA",
        license="NVIDIA Community License (NCLS) for weights — research use, not clinical",
        modality="CT",
        task="automatic multi-structure 3D CT segmentation (VISTA-3D foundation model)",
        hf_repo="MONAI/VISTA3D-HF",
        weights_subdir="vista3d",
        notes="Weights ~GBs; fetch once, then select model_id 'vista3d'.",
    ),
    "nv-segment-ct": FoundationModel(
        id="nv-segment-CT".lower(),
        display_name="NVIDIA NV-Segment-CT",
        provider="NVIDIA Medtech",
        source="https://github.com/NVIDIA-Medtech/NV-Segment-CTMR",
        license="NVIDIA Open Model Agreement — research use only, not for clinical use",
        modality="CT",
        task="automatic multi-anatomy 3D CT segmentation (132 classes incl. lesion types)",
        hf_repo="nvidia/NV-Segment-CT",
        weights_subdir="nv-segment-ct",
        notes="Same MONAI-bundle architecture as VISTA3D-CT.",
    ),
    "monai-physio": FoundationModel(
        id="monai-physio",
        display_name="MONAI Physio",
        provider="Project MONAI (NVIDIA)",
        source="https://github.com/Project-MONAI/monai-physio",
        license="Apache-2.0 (toolkit); segmentation weights inherit NV-Segment-CT license",
        modality="CT",
        task=(
            "physiological digital-twin workflows (cardiac/respiratory motion); for 3D "
            "segmentation it delegates to the NV-Segment-CT method it ships"
        ),
        hf_repo=None,
        weights_subdir="nv-segment-ct",
        delegate_to="nv-segment-ct",
        notes='Optional toolkit: pip install "monai-physio[cuda12]" (no weight files to fetch).',
    ),
}


def default_models_dir() -> Path:
    """Project models/ directory (backend/segmentation/foundation.py -> repo root)."""
    return Path(__file__).resolve().parents[2] / "models"


def get_foundation_model(model_id: str) -> FoundationModel:
    model = FOUNDATION_MODELS.get(str(model_id))
    if model is None:
        raise ModelUnavailableError(
            f"unknown foundation model {model_id!r}; known ids: {', '.join(MODEL_IDS)}"
        )
    return model


def weights_dir(models_dir: Path, model_id: str) -> Path:
    return Path(models_dir) / "foundation" / get_foundation_model(model_id).weights_subdir


def find_checkpoint(directory: Path) -> Path | None:
    """Prefer conventional names, any torch checkpoint under the model dir."""
    if not directory.is_dir():
        return None
    found = [p for p in sorted(directory.rglob("*")) if p.suffix.lower() in _CHECKPOINT_SUFFIXES]
    for prefer in ("model.pt", "checkpoint.pt", "weights.pt", "model.pth", "model.ckpt"):
        for path in found:
            if path.name.lower() == prefer:
                return path
    return found[0] if found else None


def find_config(directory: Path) -> Path | None:
    """Bundle JSON declaring a ``network`` entry usable by monai.bundle.ConfigParser."""
    if not directory.is_dir():
        return None
    candidates: list[Path] = []
    for path in sorted(directory.rglob("*.json")):
        if path.name.endswith(".meta.json") or path.name.upper().startswith("LICENSE"):
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict) and "network" in payload:
            candidates.append(path)
    if not candidates:
        return None
    for prefer in ("inference.json", "config.json", "inference.yaml.json"):
        for path in candidates:
            if path.name == prefer:
                return path
    return candidates[0]


def dependency_problem() -> str | None:
    """Actionable description of missing AI dependencies, or None when usable."""
    try:
        import torch  # noqa: F401
    except ImportError:
        return 'torch is not installed; run: pip install "torch>=2.2"'
    try:
        import monai  # noqa: F401
    except ImportError:
        return 'monai is not installed; run: pip install "monai>=1.4"'
    return None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_available(models_dir: Path, model_id: str) -> bool:
    """Ready to run: dependencies + weights + bundle config all present."""
    if dependency_problem() is not None:
        return False
    directory = weights_dir(models_dir, model_id)
    return find_checkpoint(directory) is not None and find_config(directory) is not None


def foundation_model_infos(models_dir: Path) -> list[ModelInfo]:
    """Registry entries for discover_models / GET /api/v1/models."""
    infos: list[ModelInfo] = []
    for model_id in MODEL_IDS:
        model = FOUNDATION_MODELS[model_id]
        directory = weights_dir(models_dir, model_id)
        checkpoint = find_checkpoint(directory)
        available = is_available(models_dir, model_id)
        delegate = f" (segmentation delegates to {model.delegate_to})" if model.delegate_to else ""
        fetch = _FETCH_COMMAND.format(model_id=model_id)
        notes = (
            f"foundation model · {model.provider}{delegate} | source: {model.source} "
            f"| license: {model.license} | "
            + (f"weights: {fetch}" if model.hf_repo else model.notes)
        )
        infos.append(
            ModelInfo(
                name=model_id,
                version=_sha256(checkpoint)[:12] if checkpoint else "not-downloaded",
                path=str(checkpoint) if checkpoint else None,
                input_spacing_mm=[1.0, 1.0, 1.0],
                target_organ=None,
                modality=model.modality,
                preprocessing={
                    "description": (
                        "clip to HU window, min-max normalize to [0,1], "
                        "sliding-window inference (96^3 roi, overlap 0.5)"
                    ),
                    "task": model.task,
                },
                available=available,
                notes=notes,
            )
        )
    return infos


def run_foundation_inference(
    volume: np.ndarray,
    geometry: dict,
    model_id: str,
    *,
    class_index: int | None = None,
    window_hu: tuple[float, float] = (-100.0, 300.0),
    models_dir: Path | None = None,
    roi_size: tuple[int, int, int] | None = None,
) -> tuple[np.ndarray, dict]:
    """Run a downloaded foundation bundle on one volume.

    Returns ``(mask uint8 {0,1}, provenance dict)``. Raises :class:`ModelUnavailableError`
    when torch/monai or the weights cannot be used and ``ValueError`` for bad
    ``class_index`` — never a silent fallback.
    """
    model = get_foundation_model(model_id)
    root = Path(models_dir) if models_dir is not None else default_models_dir()
    directory = weights_dir(root, model_id)

    problem = dependency_problem()
    if problem is not None:
        raise ModelUnavailableError(
            f"{model.display_name}: {problem}; or use method 'baseline'"
        )

    checkpoint = find_checkpoint(directory)
    if checkpoint is None:
        raise ModelUnavailableError(
            f"{model.display_name}: weights not found under {directory}; "
            f"run: {_FETCH_COMMAND.format(model_id=model.id)} "
            f"(license: {model.license}; source: {model.source})"
        )
    config_path = find_config(directory)
    if config_path is None:
        raise ModelUnavailableError(
            f"{model.display_name}: checkpoints present under {directory} but no bundle "
            "config JSON declaring a 'network'; re-run the fetch script to download it"
        )

    import torch
    from monai.bundle import ConfigParser
    from monai.inferers import sliding_window_inference

    # --- build network from the bundle config ---------------------------------
    try:
        parser = ConfigParser(json.loads(config_path.read_text(encoding="utf-8")))
        network = parser.get_parsed_content("network")
    except Exception as exc:
        raise ModelUnavailableError(
            f"{model.display_name}: could not build network from {config_path.name}: {exc}"
        ) from exc

    # --- load weights (never silently partial) --------------------------------
    try:
        payload = torch.load(str(checkpoint), map_location="cpu")
    except Exception as exc:
        raise ModelUnavailableError(
            f"{model.display_name}: could not read weights {checkpoint.name}: {exc}"
        ) from exc
    state = payload
    if isinstance(payload, dict):
        for key in ("network", "state_dict", "model", "model_state_dict"):
            inner = payload.get(key)
            if isinstance(inner, dict) and inner:
                state = inner
                break
    state = {
        (k[len("module.") :] if isinstance(k, str) and k.startswith("module.") else k): v
        for k, v in state.items()
        if torch.is_tensor(v)
    }
    try:
        network.load_state_dict(state)
    except RuntimeError as exc:
        raise ModelUnavailableError(
            f"{model.display_name}: bundle config {config_path.name} does not match "
            f"weights {checkpoint.name} ({exc}); re-run the fetch script"
        ) from exc
    network.eval()

    # --- documented preprocessing (recorded verbatim in provenance) -----------
    data = np.asarray(volume, dtype=np.float32)
    if data.ndim != 3:
        raise ValueError("volume must be a 3D array in (k, j, i) order")
    lo, hi = float(window_hu[0]), float(window_hu[1])
    if hi <= lo:
        raise ValueError(f"invalid HU window {window_hu!r}: max must exceed min")
    clipped = np.clip(data, lo, hi)
    normalized = (clipped - lo) / max(1e-6, hi - lo)
    inputs = torch.from_numpy(normalized[None, None, ...])

    if roi_size is None:
        roi_size = tuple(int(min(96, axis)) for axis in data.shape)
    roi_size = tuple(int(v) for v in roi_size)

    # --- sliding-window inference ---------------------------------------------
    try:
        with torch.inference_mode():
            output = sliding_window_inference(
                inputs,
                roi_size=roi_size,
                sw_batch_size=1,
                predictor=network,
                overlap=0.5,
                mode="gaussian",
            )
    except Exception as exc:
        raise ModelUnavailableError(
            f"{model.display_name}: inference failed ({type(exc).__name__}: {exc}); "
            "if memory is insufficient lower roi_size (patch inference)"
        ) from exc
    logits = output.detach().cpu().numpy()[0]  # (C, D, H, W)
    if logits.shape[1:] != data.shape:
        raise ModelUnavailableError(
            f"{model.display_name}: network output grid {tuple(logits.shape[1:])} does not "
            f"match input {tuple(data.shape)}; the bundle must run on the input grid"
        )
    channels = int(logits.shape[0])

    # --- labels: one class, or class selection over the multi-structure output --
    if channels == 1:
        scores = logits[0]
        if float(scores.min()) < 0.0:
            scores = 1.0 / (1.0 + np.exp(-scores))  # logits -> probability
        mask = (scores > 0.5).astype(np.uint8)
        class_selection: str = "single_channel_threshold_0.5"
    else:
        prediction = logits.argmax(axis=0)
        if class_index is None:
            mask = (prediction > 0).astype(np.uint8)
            class_selection = "all_foreground_classes"
        elif 0 <= int(class_index) < channels:
            mask = (prediction == int(class_index)).astype(np.uint8)
            class_selection = f"class_index {int(class_index)}"
        else:
            raise ValueError(
                f"class_index {class_index} out of range for {channels}-channel output "
                f"(expected 0..{channels - 1}, or omit for all foreground classes)"
            )

    weights_sha = _sha256(checkpoint)
    provenance = {
        "model_id": model.id,
        "model_display_name": model.display_name,
        "model_provider": model.provider,
        "source": model.source,
        "license": model.license,
        "model_path": str(checkpoint),
        "model_sha256": weights_sha,
        "bundle_config": str(config_path),
        "framework": f"torch {torch.__version__} / monai {__import__('monai').__version__}",
        "device": "cpu",
        "input_shape": list(data.shape),
        "spacing_xyz_mm": list(geometry.get("spacing_xyz_mm", (1.0, 1.0, 1.0))),
        "window_hu": [lo, hi],
        "preprocessing": "clip to HU window, min-max to [0,1]",
        "inference": f"sliding_window roi={list(roi_size)} overlap=0.5 mode=gaussian",
        "class_selection": class_selection,
        "class_index": None if class_index is None else int(class_index),
        "channel_count": channels,
        "note": "research prototype weights; not validated for clinical use",
    }
    logger.info(
        "foundation inference: model=%s classes=%s voxel_voxels=%d",
        model.id,
        class_selection,
        int(mask.sum()),
    )
    return mask, provenance