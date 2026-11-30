# Anato3D Validation Protocol

How correctness is measured in this prototype. All numbers in test reports are
**measured**, never assumed (validation plan §7). Research/education only.

## 1. Synthetic fixtures (ground truth by construction)

`tests/fixtures.py` builds de-identified CT series with known geometry:

| Fixture | Purpose |
|---|---|
| shuffled filenames | ordering must come from physical position, not names |
| reversed acquisition | slice order along the normal is canonical |
| conflicting InstanceNumber | metadata conflict is detected, not trusted |
| gap after slice N | spacing histogram + gap check flags it |
| duplicated last slice | duplicate-position check flags it |
| oblique direction cosines | orientation handling + non-axis-aligned planes |
| missing position/orientation/spacing | blocking QA, explicit error |
| mixed orientation mid-series | blocking QA |
| sphere target (known HU) | segmentation + mesh + metric sanity |

Run: `python -m pytest tests -q`

## 2. Geometry checks (GEO-001…)

- slice projection monotonic; spacing histogram consistent
- orientation orthonormal; single orientation per series
- volume round trip: world LPS mm → voxel → LPS within tolerance
- reconstructed array shape equals `(n_slices, rows, columns)`

## 3. Segmentation metrics

For prediction P and reference R on the same grid:

- **Dice** = 2|P∩R| / (|P|+|R|), in [0, 1]; both empty → 1.0
- **IoU** = |P∩R| / |P∪R|, in [0, 1]; both empty → 1.0
- **HD95** = 95th-percentile symmetric Hausdorff distance (mm, spacing-aware)
- **ASD** = average symmetric surface distance (mm)
- **Volume error %** = 100·(vol(P) − vol(R)) / vol(R)

One-empty-one-nonempty is worst case and reported explicitly; surface metrics
are then undefined and reported separately rather than silently zeroed.

## 4. Mesh QA (measured per mesh)

vertex/face counts, degenerate faces, connected components, watertightness,
bounds and surface area (mm²) and enclosed volume (mm³) — compared against the
source mask's voxel volume (`volume_deviation_pct`).

## 5. Performance

Job runtimes and progress are recorded per job (`started_at`, `finished_at`,
`runtime_seconds` on validation runs). `GET /api/v1/system/info` reports the
machine/software environment included in validation reports.

## 6. Privacy

- inputs are expected to be de-identified; no PHI is written to logs
- archive safety: zip-slip rejection, file-count and unpacked-size caps
- artifacts are local to `ANATO3D_STORAGE_ROOT`; deleting a case removes its
  artifact tree; `audit_events` record case access/changes

## 7. Known limitations (honest reporting)

- baseline segmenter = HU-window threshold + conservative cleanup; accuracy is
  organ- and dataset-dependent and is not clinical-grade
- single-case validation only; a held-out cohort is needed for aggregates
- MRI and non-axial acquisitions are out of MVP scope
- CPU-only inference may be slow on clinical-size volumes

Report template: `backend/evaluation/report.py` emits the validation JSON with
metric definitions, split note, pipeline version, runtime environment and
limitations — extend it rather than hand-writing results.
