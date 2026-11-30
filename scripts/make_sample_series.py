"""Generate a synthetic, de-identified CT sample series for the Anato3D demo.

The series contains a known sphere (soft-tissue HU) inside a water-ish body
box so segmentation, mesh and validation steps have a ground-truth-ish target.

Usage:
    python scripts/make_sample_series.py --out data/samples [--slices 24] [--size 96]

Zip the output folder and upload it from the Import page:
    cd data/samples && python -m zipfile -c sample_ct.zip sample_ct/
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Make the project root importable when run from anywhere.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.fixtures import SeriesSpec, write_series  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="data/samples", help="output directory")
    parser.add_argument("--name", default="sample_ct", help="series folder name")
    parser.add_argument("--slices", type=int, default=24, help="number of slices")
    parser.add_argument("--size", type=int, default=96, help="rows/columns per slice")
    args = parser.parse_args()

    out_root = Path(args.out)
    series_dir = out_root / args.name
    if series_dir.exists() and any(series_dir.iterdir()):
        print(f"refusing to overwrite non-empty {series_dir}")
        return 1

    spec = SeriesSpec(
        n_slices=args.slices,
        rows=args.size,
        columns=args.size,
        spacing_mm=(1.0, 1.0),
        slice_gap_mm=1.5,
        shuffle_files=True,  # filenames are meaningless; order comes from geometry
        sphere_center_kji=(args.slices // 2, args.size // 2, args.size // 2),
        sphere_radius_vox=args.size / 6.0,
    )
    paths = write_series(series_dir, spec)
    print(f"wrote {len(paths)} DICOM files to {series_dir}")
    print(f"zip and upload: cd {out_root} && python -m zipfile -c {args.name}.zip {args.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
