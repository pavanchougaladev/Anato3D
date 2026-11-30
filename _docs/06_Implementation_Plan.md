DELIVERY PLAN  |  ANATO3D
# Implementation Plan
Milestones, sequencing, repository layout, backlog, dependencies and delivery checklist.
|  |
|---|

| Version | 1.0 | Date | 15 October 2026 |
|---|---|---|---|
| Status | Prototype planning | Audience | Student / hackathon team |

## 1. Delivery strategy
Build one end-to-end CT workflow and test geometry from the beginning. Keep segmentation modular so a baseline algorithm can be replaced by an AI model without rewriting import, volume geometry, viewer or export logic.
| Critical sequencing<br>Do not train or integrate an advanced model before validating DICOM series grouping, slice order, orientation, voxel spacing and physical coordinate transforms. |
|---|

## 2. Milestones
| Phase | Work items | Deliverable / exit criteria |
|---|---|---|
| 0. Scope and setup | Select target organ, modality, dataset, repo conventions, dependency pinning and privacy rules. | A documented MVP scope; sample dataset; runnable empty app. |
| 1. DICOM ingest | Archive safety, file parsing, series grouping, metadata extraction and file hashing. | Import report with series inventory and parse errors. |
| 2. Geometry QA | Slice projection/order, orientation checks, spacing analysis, gaps/duplicates and synthetic fixtures. | Pass/fail geometry report and tested volume builder. |
| 3. Viewer | Linked orthogonal slices, cursor coordinates, window/level and series metadata panel. | User can visually validate spatial placement. |
| 4. Segmentation | Baseline mask; integrate suitable pretrained model; save revisions and provenance. | One target structure segmented and editable. |
| 5. Mesh and measurements | Surface extraction, conservative cleanup, units, topology checks and export. | 3D mesh plus QA and measurement report. |
| 6. Evaluation | Held-out labels, segmentation metrics, runtimes, memory and robustness tests. | Measured test report with failures and limitations. |
| 7. Demo packaging | Clean installation, sample case, slides/demo script, usage docs and artifact exports. | Reproducible demo from setup to final export. |

## 3. Implementation backlog by workstream
| Workstream | Initial tasks | Done when |
|---|---|---|
| DICOM / geometry | Reader, series grouping, orientation validation, spacing histogram, gap detector, transform tests. | All declared synthetic geometry tests pass; warnings are explicit. |
| API / jobs | Case, import, series, job and artifact routes; job state machine; background worker. | Long jobs do not block API; errors and retries are traceable. |
| Segmentation | Dataset adapter, preprocessing, model loader, inference wrapper, mask export, editing revision. | Model input assumptions are enforced and outputs align with source volume. |
| Mesh | Surface extraction, decimation settings, topology QA, unit-aware exports. | Mesh opens in another viewer and agrees with source labelmap. |
| Frontend | Import wizard, series picker, viewer, layers, progress state, quality report, export. | User can complete demo path without hidden manual steps. |
| Database / storage | Schema migrations, artifact layout, metadata sidecars, cleanup and audit. | Artifact lineage and retention/deletion behavior are verified. |
| Evaluation | Synthetic cases, held-out references, metric runner, performance logs. | Report contains raw test details, averages and failure examples. |

## 4. Repository structure
anato3d/
  frontend/src/{pages,components,imaging-viewer,api}/
  backend/
    api/{routes,schemas}/
    dicom/{importer.py,metadata.py,geometry.py,quality_checks.py}
    reconstruction/{volume_builder.py,resampling.py}
    segmentation/{baseline.py,inference.py,correction.py}
    mesh/{generate.py,validate.py,export.py}
    evaluation/{metrics.py,report.py}
    database/
  tests/{test_dicom_geometry.py,test_slice_ordering.py,test_spacing.py,
         test_segmentation.py,test_mesh.py}
  data/{samples,test_fixtures}/
  models/
  docs/{architecture.md,validation_protocol.md}
  docker-compose.yml
  README.md
## 5. Development and integration order
Create synthetic DICOM fixtures early: known image dimensions, orientation, origin, spacing, shuffled filenames and deliberately introduced gaps.
Implement geometry logic with SimpleITK/pydicom and verify it independently of the frontend.
Persist the volume geometry sidecar before building viewer interactions.
Build the viewer against a small known volume before integrating full clinical-sized scans.
Add segmentation only after the reconstructed volume and viewer have passed geometry checks.
Make mesh generation consume the saved segmentation artifact and its geometry, not UI state.
Automate validation and include the test report in the final demo package.
## 6. Dependencies and environments
| Environment | Recommendation |
|---|---|
| Development | Python virtual environment; pinned backend requirements; Node LTS and lockfile for frontend. |
| Local demo | Single-machine deployment; worker process; local artifact store; no public exposure by default. |
| Optional containerization | Docker Compose for API, worker and PostgreSQL; GPU runtime is optional and hardware-dependent. |
| CI checks | Linting, unit tests, synthetic geometry tests, API contract tests and artifact export smoke test. |
| Configuration | Environment variables for paths, DB URLs and model location; never commit secrets. |

## 7. Risks and mitigation actions
| Risk | Early signal | Mitigation |
|---|---|---|
| Scope expands to all organs/modalities | Model selection and QA become unbounded | Freeze first anatomy/modality; treat expansion as later releases. |
| GPU memory is insufficient | Inference fails on full-resolution volume | Patch/tile inference, target spacing, CPU fallback when practical; report limitations. |
| AI weights/license unsuitable | Cannot redistribute model or weights | Check license, use documented model source and list dependency in submission. |
| DICOM edge cases consume time | Repeated geometry failures in real-world files | Use clear supported-input contract and synthetic test matrix; log unsupported conditions. |
| Visual result mistaken for clinical proof | Presentation focuses only on 3D appearance | Always show source slices, QA, metrics and explicit research-only limitation. |

## 8. Final deliverables checklist
Source code with environment setup and run instructions.
De-identified sample data or instructions to obtain the permitted benchmark dataset.
DICOM metadata and geometry QA example report.
Reconstructed volume, segmentation mask, 3D mesh and metadata sidecar.
Validation results with metric definitions, test split and machine/software details.
Architecture diagram, product/technical requirements, limitations and known failure cases.
Recorded demo flow or live demonstration script.