PROJECT PACK  |  ANATO3D
# Project Overview and Document Index
A packaged specification for a DICOM-to-3D anatomical reconstruction prototype.
|  |
|---|

| Version | 1.0 | Date | 15 October 2026 |
|---|---|---|---|
| Status | Prototype planning | Audience | Student / hackathon team |

## Project snapshot
Anato3D is a research and visualization prototype that converts a supported DICOM image series into a spatially correct 3D volume, assists with anatomical segmentation, generates a 3D surface model, and reports measurable quality checks.
| Recommended MVP scope<br>Start with one de-identified CT series and one target organ (recommended: spleen or liver). Preserve geometry and demonstrate validation before expanding to other anatomy or MRI. X-ray-only inputs are not treated as volumetric CT/MRI series. |
|---|

## Included documents
| File | Purpose | Use it for |
|---|---|---|
| 01_PRD.docx | Product Requirements Document | Define goals, users, scope, features and acceptance criteria. |
| 02_TRD.docx | Technical Requirements Document | Choose components and specify DICOM processing, segmentation, mesh and APIs. |
| 03_Application_Flow.docx | Application flow and state handling | Build the end-to-end user journey and recovery paths. |
| 04_UI_UX_Brief.docx | UI/UX design brief | Design the viewer, controls, feedback states and accessibility. |
| 05_Backend_Database_Schema.docx | Data model and database schema | Implement PostgreSQL tables, relationships, storage and integrity rules. |
| 06_Implementation_Plan.docx | Implementation and delivery plan | Sequence work, define milestones, repo structure and task checklist. |
| 07_Validation_Testing_Plan.docx | Validation and testing plan | Test geometry, segmentation, mesh quality, performance and privacy. |

## Recommended reading and build order
Read the PRD first and lock the first target anatomy and modality.
Use the TRD to implement DICOM ingestion and geometry QA before AI work.
Build the application flow and UI around real processing states and warnings.
Create the database and artifact-storage layout before asynchronous processing jobs.
Use the validation plan from the first commit, not only at the end.
Complete one end-to-end case before adding organs, modalities or complex automation.
## Shared assumptions
| Area | Baseline assumption |
|---|---|
| Input | De-identified DICOM CT series for the MVP; MRI is a later extension. |
| Anatomy | One target organ, initially spleen or liver. |
| Processing | Python backend, local processing for prototype, background job state for long tasks. |
| Viewer | React/TypeScript with VTK.js or a 3D Slicer-based research workflow. |
| AI | Use a suitable pretrained model or baseline; do not claim clinical-grade generalization. |
| Outputs | Geometry-preserving volume, segmentation mask, mesh, measurements, validation report. |
| Safety | Research/education use only; no autonomous diagnosis or claim of clinical readiness. |

## Definition of done
A shuffled but valid DICOM series is reconstructed in correct physical order and orientation.
Unsupported or inconsistent geometry is surfaced through a clear quality report.
One anatomical structure can be segmented, reviewed and exported.
The mesh can be inspected in 3D and traced to its source segmentation and processing settings.
The test report includes measured metrics and observed limitations, not invented or assumed results.
## References and implementation resources
DICOM PS3.3, Image Plane Module — Standard definition for image position, orientation and pixel spacing. https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_C.7.6.2.html
3D Slicer documentation — Medical image visualization, DICOM, segmentation and model workflows. https://slicer.readthedocs.io/
MONAI documentation — Medical imaging AI and deep-learning framework. https://docs.monai.io/
MONAI Label documentation — AI-assisted annotation and interactive segmentation workflows. https://docs.monai.io/projects/label/en/latest/
Medical Segmentation Decathlon — Research benchmark datasets for medical image segmentation, including spleen CT. http://medicaldecathlon.com/