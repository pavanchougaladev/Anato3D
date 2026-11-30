# Anato3D Architecture

Research prototype: DICOM → 3D reconstruction, segmentation, mesh, validation.
Local-first; no clinical use.

## Components

```
┌────────────┐   /api/v1 (JSON, PNG)   ┌──────────────┐   polls    ┌────────────┐
│  Frontend  │ ───────────────────────▶│  FastAPI app │◀───────────│ Job worker │
│ React/TS   │  same origin (/api/v1)  │  (uvicorn)   │  DB queue  │ (embedded  │
│ 2D + 3D UI │                         └──────┬───────┘            │  or split) │
└────────────┘                                │                    └─────┬──────┘
                                     SQLAlchemy ORM                   │
                                              │                        │
                                      ┌───────▼────────┐        ┌──────▼──────┐
                                      │ SQLite / Post- │        │ Artifact    │
                                      │ greSQL         │        │ store       │
                                      │ cases, series, │        │ volumes,    │
                                      │ jobs, segs,    │        │ masks,      │
                                      │ meshes, ...    │        │ meshes,     │
                                      └────────────────┘        │ reports     │
                                                                └─────────────┘
```

- **Frontend** (`frontend/`): React + TypeScript, Vite. Built assets are
  served by FastAPI itself, so the whole app lives at one origin
  (`http://127.0.0.1:8000`); the Vite dev server (`npm run dev`, port 5173)
  exists for hot-reload development only and proxies `/api` to the backend.
  Fetches windowed PNG slices and a compact triangle soup for the 3D viewport,
  so the browser never parses raw medical formats. Software-rendered viewports
  (no WebGL) keep the demo deterministic.
- **API** (`backend/api/`): FastAPI, routes under `/api/v1`. Every
  job-producing endpoint returns `202 {job_id}` immediately. Optional
  `X-API-Key` guard (`ANATO3D_API_KEY`) for hosted use.
- **Worker** (`backend/jobs/`): polls `processing_jobs`, claims one job at a
  time via the state machine, runs the matching handler. Embedded thread by
  default; `python -m backend.jobs.worker` runs it as a separate process.
- **Storage** (`backend/storage.py`): per-case artifact tree under
  `ANATO3D_STORAGE_ROOT`, JSON sidecars next to binaries, downloads gated by
  path containment.

## Job state machine

```
queued ──▶ running ──▶ succeeded
              │    └─▶ needs_review   (e.g. geometry warnings accepted)
              │    └─▶ failed         (error_code + summary recorded)
queued/running ──▶ cancelled
failed/cancelled ──▶ queued           (retry, idempotent)
```

Job types: `import`, `reconstruct`, `segment`, `edit`, `mesh`, `validate`.
Each records `config` (inputs), `result` (outputs), `progress`, timestamps and
`pipeline_version`, giving full traceability from artifact back to inputs.

## Geometry contract

- Volumes keep the **original slice grid** (no implicit resampling).
- Every volume/mask carries a sidecar with `origin_xyz_mm`,
  `spacing_xyz_mm (x, y, z)`, `direction_matrix`, convention = **DICOM LPS**,
  units = mm, and array index order `(k, j, i) = (slice, row, column)`.
- Slices are ordered by physical projection onto the plane normal; filenames
  and InstanceNumber are ignored (a shuffled series must reconstruct correctly).
- Geometry QA runs at import time; `blocked` refuses reconstruction,
  `warning` requires `allow_warnings=true` plus a documented override reason.

## Data model (see 05_Backend_Database_Schema)

`cases → studies → series → (dicom_instances | processing_jobs)`
`processing_jobs → segmentations → (meshes | measurements)`
`processing_jobs → validation_runs`; `artifacts` link outputs to their job;
`audit_events` record case access/changes.

## Segmentation revisions

Automated predictions and manual corrections are both immutable revisions:
`PATCH /segmentations/{id}` with brush strokes creates revision N+1 with
`source_segmentation_id` pointing at its parent. The original prediction is
never overwritten.

## Frontend pages

1. **Dashboard** — cases, create/delete.
2. **Import** — zip upload, series inventory, geometry QA report, reconstruct.
3. **Segmentation** — slice viewer (axial/coronal/sagittal) with mask overlay,
   brush/erase strokes saved as revisions, measurements.
4. **Mesh** — mesh job, QA report, interactive 3D viewport, STL/OBJ export.
5. **Validation & Export** — reference comparison metrics, history, artifact
   downloads.
