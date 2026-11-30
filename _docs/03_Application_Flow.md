WORKFLOW SPECIFICATION  |  ANATO3D
# Application Flow and Workflow Specification
User journey, processing states, review gates and failure recovery.
|  |
|---|

| Version | 1.0 | Date | 15 October 2026 |
|---|---|---|---|
| Status | Prototype planning | Audience | Student / hackathon team |

## 1. Workflow objective
The workflow guides a user from DICOM import to a validated, exportable 3D anatomical model. It makes geometry and data-quality review an explicit gate before reconstruction and keeps the source series available throughout the process.

Figure 1. Primary application flow, including the warning review path.
## 2. Main user journey
| Step | User action | System behavior | User-visible result |
|---|---|---|---|
| 1. Create project | Create a case/project and set display name. | Create project metadata and storage namespace. | Project dashboard with a unique case ID. |
| 2. Import | Upload DICOM folder or ZIP. | Validate archive; parse instances; calculate file hashes. | Upload/import progress and file-level errors. |
| 3. Choose series | Review study and series list. | Group by UIDs and compatible acquisition metadata. | Series table with modality, dimensions, slices and status. |
| 4. Geometry QA | Open quality report. | Check orientation, spacing, duplicate positions and gaps. | Pass/warning/blocked status with detail. |
| 5. Reconstruct | Confirm selected series and run. | Build volume with origin, direction, spacing and intensity handling. | Volume viewer and reconstruction metadata. |
| 6. Inspect slices | Navigate linked axial/coronal/sagittal views. | Synchronize crosshairs and physical coordinates. | Consistent multi-planar review. |
| 7. Segment | Run model or baseline. | Queue inference, record model/parameters and save mask. | Segmentation overlay and processing status. |
| 8. Review/edit | Correct boundaries and save revision. | Store revision and preserve original prediction. | Accepted labelmap and change history. |
| 9. Generate mesh | Choose surface options and run. | Extract surface and compute mesh QA. | Rotatable 3D model and geometry report. |
| 10. Validate/export | Run checks and download artifacts. | Calculate metrics when references exist; package metadata. | Mesh, mask and validation report. |

## 3. Quality gates
| Gate | Blocking examples | Expected action |
|---|---|---|
| Import gate | Unreadable files, malicious archive paths, unsupported object type | Reject unsafe files; show exact import error. |
| Series gate | Mixed orientations, incompatible dimensions or wrong series type | Require series selection or mark unsupported. |
| Geometry gate | Missing positions, duplicate positions, large unexplained gaps | Warn or block reconstruction; allow documented override only where justified. |
| Segmentation gate | Model incompatible with modality/spacing or inference failure | Do not create a misleading success state; show logs and retry options. |
| Mesh gate | Empty surface, invalid topology, failed coordinate transform | Keep mask; mark mesh job failed and provide diagnostic. |
| Export gate | Missing units, source linkage or incomplete artifacts | Do not label package validated until requirements pass. |

## 4. Processing job lifecycle
| Status | UI presentation | User actions |
|---|---|---|
| Queued | Waiting indicator; position where available | Cancel if safe. |
| Running | Progress stage and elapsed time | View logs summary or cancel. |
| Needs review | Warning indicator plus explanation | Inspect warning, accept with documentation or re-run. |
| Succeeded | Completed indicator with artifact links | Open, validate, export. |
| Failed | Error state with short message and correlation/job ID | Open diagnostic details, correct input, retry. |
| Cancelled | Cancelled label; partial artifacts marked incomplete | Restart as a new job. |

## 5. Recovery scenarios
Import is partially readable. Show valid and invalid files; permit continued import only if a coherent series can be established.
Series geometry is nonuniform. Display slice-position plot and gap list; preserve source geometry or block unsupported reconstruction.
Segmentation is poor. Allow manual correction or model change; preserve prior mask and evaluation results.
Browser viewer cannot load full mesh. Keep artifacts safe; offer reduced visualization mesh while preserving full-resolution export.
Worker crashes. Store failure state and log reference; retry only idempotent stages and avoid duplicate artifact records.
Export fails. Retain completed model and retry packaging without rerunning expensive reconstruction.
## 6. Navigation and artifact traceability
Every result links to case, study, series, source artifact hash, processing job and pipeline/model versions.
Users can navigate from a mesh to its segmentation and from the segmentation to the source volume.
Editing a mask creates a new revision; do not silently overwrite the original automated output.
Warnings remain visible in exports and the audit trail, even after a user accepts them.
## 7. Demo walkthrough checklist
Upload a de-identified CT case and show parsed series metadata.
Demonstrate one synthetic or sample geometry warning and explain the resulting gate.
Show synchronized slice views and a segmented target organ.
Generate the mesh and inspect its physical measurement display.
Show actual validation metrics and export the model plus report.