# Models

Optional AI segmentation models live here.

The baseline pipeline (`method: "baseline"`) runs without any model. To enable
`method: "ai"`:

1. Export a **TorchScript** model that maps a (1, 1, D, H, W) float32 volume
   (target spacing applied, documented in your model card) to a (1, 2, D, H, W)
   logits tensor (background + organ).
2. Place it here, e.g. `models/spleen_ts.pt` — optionally with a `*.json`
   sidecar declaring target organ, modality and preprocessing expectations
   (see `GET /api/v1/models` for the discovered list).
3. Check the model's license permits your use and redistribution; list the
   model source and license in your submission.

Requires the optional dependencies from requirements.txt:

    pip install "torch>=2.2" "monai>=1.4"

Notes:
- model weights are never committed to the repository
- inference falls back to clear `MODEL_UNAVAILABLE` job failures, never silent
  wrong results
- if GPU memory is insufficient, prefer patch/tile inference or target-spacing
  resampling, and report the limitation

## Foundation models (optional)

Three NVIDIA/MONAI foundation models are registered in the backend
(`backend/segmentation/foundation.py`) and selectable via `model_id` on
`POST /api/v1/series/{id}/segmentations`:

| model_id | Model | Source | License (see model card) |
|---|---|---|---|
| `vista3d` | NVIDIA VISTA-3D (multi-structure CT) | [Project-MONAI/VISTA](https://github.com/Project-MONAI/VISTA) | NCLS v1 weights — research/not clinical |
| `nv-segment-ct` | NVIDIA NV-Segment-CT (132 classes, CT) | [huggingface.co/nvidia/NV-Segment-CT](https://huggingface.co/nvidia/NV-Segment-CT) | NVIDIA Open Model Agreement — research only |
| `monai-physio` | [MONAI Physio](https://github.com/Project-MONAI/monai-physio) (4D physio workflows; 3D segmentation delegates to NV-Segment-CT) | Project MONAI | Apache-2.0 toolkit; NV-Segment-CT weight terms apply |

Fetch weights (~GBs, never committed) — read the printed license terms first:

```bash
pip install "torch>=2.2" "monai>=1.4" "huggingface_hub>=0.23"
python scripts/fetch_foundation_models.py --dry-run              # list remote files
python scripts/fetch_foundation_models.py --model all --accept-licenses
pip install "monai-physio[cuda12]"                               # optional physio toolkit
```

Example request:

```json
POST /api/v1/series/{series_id}/segmentations
{"method": "ai", "organ": "spleen", "model_id": "vista3d", "class_index": 1}
```

- `class_index` selects one class out of the multi-structure logits; omit it to
  get the union of all foreground classes recorded as `all_foreground_classes`.
- `GET /api/v1/models` reports each model's availability (weights + deps) so
  the UI can disable unavailable choices.
- Missing weights/deps fail the segment job with `MODEL_UNAVAILABLE` and the
  exact fetch command — never a silent fallback to a different model.
- Inference runs sliding-window on CPU here; for GPU set the device yourself
  or run patch inference and record the limitation in reports.

## Foundation models (optional, higher accuracy)

Three pretrained foundation models are registered and selectable via
`model_id` on `POST /api/v1/series/{id}/segmentations` (with `method: "ai"`):

| id | Model | What it gives you | License (verify before use) |
|---|---|---|---|
| `vista3d` | NVIDIA VISTA-3D | automatic multi-structure 3D CT segmentation | NVIDIA Community License (NCLS) for weights — research use |
| `nv-segment-ct` | NVIDIA NV-Segment-CT | 132-class automatic CT segmentation | NVIDIA Open Model Agreement — research use only |
| `monai-physio` | MONAI Physio | physiological digital-twin workflows; for segmentation it delegates to NV-Segment-CT | Apache-2.0 toolkit; NV-Segment-CT weight terms apply |

Fetch weights (never committed; downloads land in `models/foundation/<id>/`):

```bash
python scripts/fetch_foundation_models.py --dry-run
python scripts/fetch_foundation_models.py --model all --accept-licenses
pip install "huggingface_hub>=0.23"         # required by the fetch script
pip install "torch>=2.2" "monai>=1.4"       # required by inference
pip install "monai-physio[cuda12]"           # optional toolkit
```

Example request:

```bash
POST /api/v1/series/{series_id}/segmentations
{"method": "ai", "organ": "spleen", "model_id": "vista3d", "class_index": null}
```

- `class_index` picks one label out of the multi-structure output; omit it to
  return all foreground classes as one mask.
- Research/education only — these weights are **not** validated for clinical
  use; report them in any submission along with their source and license.
- If weights are missing, the segment job fails `MODEL_UNAVAILABLE` with the
  exact fetch command — no silent fallback to a different model.
