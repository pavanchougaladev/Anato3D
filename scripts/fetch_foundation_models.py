#!/usr/bin/env python3
"""Download foundation-model weights and bundle configs into models/foundation/.

Research/education use only — never for clinical or diagnostic use. Weights are
large (GBs) and are never committed; this script fetches them on demand.

Models covered:
  vista3d        NVIDIA VISTA-3D            (MONAI bundle, NCLS v1 weights)
  nv-segment-ct  NVIDIA NV-Segment-CT       (MONAI bundle, NVIDIA Open Model License)
  monai-physio   MONAI Physio toolkit       (pip package; no weight files to fetch)

Usage:
    # list what would be fetched, download nothing (license text still printed)
    python scripts/fetch_foundation_models.py --dry-run
    python scripts/fetch_foundation_models.py --dry-run --model vista3d

    # actually fetch (requires reading + accepting each license)
    python scripts/fetch_foundation_models.py --model vista3d --accept-licenses
    python scripts/fetch_foundation_models.py --model all --accept-licenses

Exit codes: 0 = success, 2 = license not accepted, 3 = network/dependency error.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from backend.segmentation.foundation import (  # noqa: E402
    FOUNDATION_MODELS,
    MODEL_IDS,
    find_checkpoint,
    find_config,
    weights_dir,
)

LICENSE_ACK_PHRASE = "--accept-licenses"


def _summary(model_id: str) -> str:
    m = FOUNDATION_MODELS[model_id]
    return (
        f"  {m.id}\n"
        f"    provider : {m.provider}\n"
        f"    source   : {m.source}\n"
        f"    license  : {m.license}\n"
        f"    task     : {m.task}\n"
        f"    weights  : {m.hf_repo or '(none: pip package)'}"
    )


def _list_remote(model_id: str) -> int:
    """List the files a fetch would download (no bytes transferred)."""
    m = FOUNDATION_MODELS[model_id]
    if not m.hf_repo:
        print(f"{model_id}: no weight files (install instead: {m.notes})")
        return 0
    try:
        from huggingface_hub import HfApi
    except ImportError:
        print(
            "huggingface_hub is not installed; run: pip install 'huggingface_hub>=0.23'",
            file=sys.stderr,
        )
        return 3
    try:
        files = HfApi().list_repo_files(m.hf_repo)
    except Exception as exc:
        print(f"{model_id}: could not reach {m.hf_repo}: {exc}", file=sys.stderr)
        print(
            "  check your network / HF token (gated repos: huggingface-cli login)",
            file=sys.stderr,
        )
        return 3
    total = len(files)
    print(f"{model_id}: {m.hf_repo} has {total} files:")
    for name in files[:40]:
        print(f"    {name}")
    if total > 40:
        print(f"    ... and {total - 40} more")
    return 0


def _download(model_id: str, dest_root: Path) -> int:
    m = FOUNDATION_MODELS[model_id]
    if not m.hf_repo:
        print(f"{model_id}: no weight files to fetch.")
        print(f"  install the toolkit: pip install 'monai-physio[cuda12]'  # see {m.source}")
        return 0
    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        print(
            "huggingface_hub is not installed; run: pip install 'huggingface_hub>=0.23'",
            file=sys.stderr,
        )
        return 3

    target = weights_dir(dest_root, model_id)
    print(f"{model_id}: downloading {m.hf_repo} -> {target}")
    try:
        snapshot_download(
            repo_id=m.hf_repo,
            local_dir=str(target),
            # Bundle configs + weights only: config/inference json, torch checkpoints.
            allow_patterns=[
                "*.json",
                "*.yaml",
                "*.yml",
                "*.pt",
                "*.pth",
                "*.ckpt",
                "*.safetensors",
                "README*",
                "LICENSE*",
                "*license*",
            ],
        )
    except Exception as exc:
        print(f"{model_id}: download failed: {exc}", file=sys.stderr)
        return 3

    ckpt = find_checkpoint(target)
    cfg = find_config(target)
    print(f"{model_id}: checkpoint: {ckpt or 'NOT FOUND'}")
    print(f"{model_id}: bundle config: {cfg or 'NOT FOUND'}")
    if ckpt is None:
        print(
            f"{model_id}: weights missing after download; the layout may have changed - "
            f"inspect {target} and update the allow_patterns in this script.",
            file=sys.stderr,
        )
        return 3
    if cfg is None:
        print(
            f"{model_id}: no bundle config declaring a 'network' found under {target}; "
            "inference will refuse until one is present (see models/README.md).",
            file=sys.stderr,
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--model",
        choices=[*MODEL_IDS, "all"],
        default="all",
        help="which model(s) to handle (default: all)",
    )
    parser.add_argument(
        "--dest",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "models" / "foundation",
        help="destination directory (default: models/foundation)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="list remote files without downloading anything",
    )
    parser.add_argument(
        "--accept-licenses",
        action="store_true",
        dest="accept_licenses",
        help=f"confirm you have read and accept each model's license (required to download)",
    )
    args = parser.parse_args(argv)

    ids = list(MODEL_IDS) if args.model == "all" else [args.model]

    print("Foundation model licenses (research/education only, never clinical use):")
    for mid in ids:
        print(_summary(mid))
    print()

    if args.dry_run:
        # Listing is informational and transfers no weights: no license gate.
        status = 0
        for mid in ids:
            status = max(status, _list_remote(mid))
        return status

    if not args.accept_licenses:
        print(
            "Refusing to download: licenses were not accepted.\n"
            f"  Re-run with {LICENSE_ACK_PHRASE} once you have read the terms above:\n"
            "    python scripts/fetch_foundation_models.py "
            f"--model {args.model} {LICENSE_ACK_PHRASE}",
            file=sys.stderr,
        )
        return 2

    status = 0
    for mid in ids:
        status = max(status, _download(mid, args.dest))
    if status == 0:
        print("\nDone. Select a model with model_id=... on POST /api/v1/series/{id}/segmentations")
    return status


if __name__ == "__main__":
    raise SystemExit(main())