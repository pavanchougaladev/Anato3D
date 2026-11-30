PRODUCT SPECIFICATION  |  ANATO3D
# Product Requirements Document (PRD)
Product goals, scope, users, functional requirements and acceptance criteria.
|  |
|---|

| Version | 1.0 | Date | 15 October 2026 |
|---|---|---|---|
| Status | Prototype planning | Audience | Student / hackathon team |

## 1. Product summary
Anato3D is a medical imaging research tool that imports DICOM image series, validates spatial metadata, reconstructs a physical 3D volume, identifies selected anatomy, creates a surface mesh, and enables interactive visualization and quantitative inspection.
## 2. Problem statement
Reviewing anatomy through individual 2D slices requires the user to mentally combine spatial information across a stack. Incomplete or inconsistent geometry, patient motion, low image quality and segmentation errors can propagate into a misleading 3D representation. A usable workflow must treat metadata correctness and validation as first-class outputs, not assume a successful-looking mesh is accurate.
## 3. Product goals
Geometry-preserving reconstruction. Use DICOM positions, orientations and physical spacing to establish the 3D coordinate system.
Transparent quality checks. Flag missing slices, duplicate positions, spacing irregularities and unsupported geometry.
Reviewable segmentation. Combine automation with manual correction and preserve links to the original scan.
Usable 3D model. Generate a surface mesh with traceable units and measurable properties.
Evidence-based evaluation. Report results on test datasets and reference annotations, including limitations.
## 4. Non-goals for the MVP
Supporting all organs and all imaging modalities in the first release.
Reconstructing a clinically meaningful volume from arbitrary single-view X-ray images.
Providing automated diagnosis, clinical decision recommendations or guaranteed surgical accuracy.
Training a foundation segmentation model from scratch.
Silently repairing unreliable geometry or hiding data-quality warnings.
## 5. Target users
| User group | Primary tasks | Needs |
|---|---|---|
| Medical imaging researcher | Inspect volumes and compare algorithm outputs | Reproducibility, metadata visibility, quantitative metrics. |
| Clinician / radiologist reviewer | Explore selected anatomy in 3D | Reliable context, source-slice linkage, clear limitations. |
| Biomedical engineering student | Build and test processing algorithms | Modular pipeline, sample datasets, documented APIs. |
| AI/ML researcher | Evaluate segmentation models | Reference labels, standardized preprocessing, metric reports. |
| Surgical-planning researcher | Inspect spatial relationships | Physical measurements, orientation fidelity and exportability. |

## 6. MVP scope
| In scope | Out of scope until later |
|---|---|
| De-identified CT DICOM series; series selection; geometry checks; volume reconstruction. | Multi-site production deployment and complete enterprise PACS integration. |
| Orthogonal slice viewer and basic window/level tools. | Advanced radiology reporting or clinical sign-off workflows. |
| One selected organ segmentation with manual correction. | Reliable auto-segmentation for every organ and pathology. |
| 3D surface mesh; rotation/zoom; measurements; STL/OBJ export. | Fabrication-ready models for all surgical use cases. |
| Quantitative evaluation against reference labels and synthetic geometry tests. | Claims of regulatory clearance or clinical validation. |

## 7. Functional requirements
| ID | Requirement | Priority | Acceptance evidence |
|---|---|---|---|
| FR-01 | Import a DICOM folder or ZIP and group files by study/series. | Must | Series inventory with parse errors and counts. |
| FR-02 | Extract patient-independent geometry and acquisition metadata. | Must | Metadata report with missing fields noted. |
| FR-03 | Order slices from physical positions and compatible orientations. | Must | Passes shuffled-file geometry fixtures. |
| FR-04 | Flag duplicate positions, gaps, inconsistent spacing/orientation and unsupported frames. | Must | Warning/error output for each test fixture. |
| FR-05 | Build volume with explicit origin, spacing, direction and coordinate convention. | Must | Synthetic coordinate round-trip tests pass. |
| FR-06 | Show axial, coronal and sagittal views and link their crosshairs. | Must | Crosshair and position agree among views. |
| FR-07 | Run segmentation for one target structure and allow manual edits. | Must | Editable labelmap can be saved and reloaded. |
| FR-08 | Generate and refine surface mesh from accepted segmentation. | Must | Mesh is aligned and units are recorded. |
| FR-09 | Display physical measurements and mesh quality flags. | Must | Report records units, method and warnings. |
| FR-10 | Export mesh, segmentation and validation report. | Must | Exports reopen with expected geometry. |
| FR-11 | Record pipeline and model versions for reproducibility. | Should | Job record contains inputs/configuration versions. |
| FR-12 | Support additional organs and MRI through modular components. | Later | Architecture has modality-specific adapters. |

## 8. Non-functional requirements
| Category | Requirement |
|---|---|
| Accuracy and integrity | All coordinate transforms and derived files must preserve or explicitly document physical geometry. |
| Robustness | Malformed or unsupported series must fail clearly; jobs must not report success on partial outputs. |
| Usability | Users can see progress, warnings, cancellation status and actionable error details. |
| Performance | Long-running tasks execute outside request/response threads and report progress. |
| Privacy | Use de-identified inputs; limit patient metadata; protect stored files and access paths. |
| Reproducibility | Record pipeline version, model version, parameters and source artifact hashes. |
| Maintainability | Separate ingestion, geometry, segmentation, mesh generation and UI layers. |

## 9. User stories and acceptance
As a researcher, I can import a scan and see whether the geometry is safe to reconstruct before expensive processing starts.
As a reviewer, I can navigate from a 3D surface point back to the relevant source slice or orthogonal slice position.
As a model developer, I can compare predicted segmentation to a reference label and export quantitative results.
As a user, I can correct a segmentation and retain the original prediction as a separate version.
As a project owner, I can show performance and failure cases in a reproducible report.
## 10. Key risks and dependencies
| Risk | Impact | Mitigation |
|---|---|---|
| Wrong slice ordering or orientation | Anatomically misleading volume | Synthetic geometry tests and geometry QA gate. |
| Poor generalization of AI model | Wrong anatomical boundary | Choose target-specific model; hold-out evaluation; manual review. |
| Over-smoothing mesh | Loss of small structures | Compare mesh to labelmap; make smoothing configurable and conservative. |
| Large scans overload browser | Unusable interaction | Precompute meshes, use level-of-detail or decimation with traceable settings. |
| Sensitive patient metadata leaks | Privacy breach | De-identification, access controls, safe filenames and repository exclusions. |

| Product boundary<br>Anato3D is a research/education prototype. Clinical use, diagnosis, treatment planning or surgical decisions require separate clinical validation, governance and appropriate regulatory review. |
|---|

## 11. Decisions to lock before implementation
| Decision | Recommended default | Why it matters |
|---|---|---|
| First anatomy | Spleen or liver on CT. | Controls model choice, dataset selection and acceptance criteria. |
| Benchmark dataset | Use a clearly licensed, de-identified dataset with reference masks. | Makes segmentation results reproducible and comparable. |
| Deployment mode | Local-first prototype with a separate worker process. | Reduces privacy exposure and avoids blocking the API during inference. |
| Viewer strategy | Choose either custom React/VTK.js or a 3D Slicer-led workflow for the first demo. | Avoids building two full viewers before the pipeline is proven. |
| Validation reviewer | Identify who reviews labels and geometry outputs. | Defines what counts as acceptable anatomical output and limits claims. |