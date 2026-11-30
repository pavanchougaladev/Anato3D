TECHNICAL SPECIFICATION  |  ANATO3D
# Technical Requirements Document (TRD)
Architecture, DICOM geometry processing, segmentation, mesh generation, APIs and security.
|  |
|---|

| Version | 1.0 | Date | 15 October 2026 |
|---|---|---|---|
| Status | Prototype planning | Audience | Student / hackathon team |

## 1. Technical overview
Use a modular Python processing backend with a React/TypeScript viewer. Persist structured job and artifact metadata in a relational database; keep large DICOM and derived imaging artifacts in file/object storage. Treat the physical coordinate system as authoritative and validate every transform.

Figure 1. Logical components and principal data paths.
## 2. Recommended stack
| Layer | Recommended components | Responsibility |
|---|---|---|
| Frontend | React, TypeScript, VTK.js or a compatible medical imaging viewer | Upload, slice views, overlays, 3D inspection, job progress. |
| API | Python, FastAPI, Pydantic | Input validation, case/series endpoints, jobs, permissions. |
| DICOM | pydicom, SimpleITK | Metadata parsing, image IO, physical geometry, resampling. |
| Image processing | NumPy, SciPy, scikit-image | Filtering, connected components, basic segmentation and mesh prep. |
| AI | PyTorch, MONAI, optional MONAI Label | Segmentation inference, preprocessing and interactive annotation support. |
| Mesh | VTK / marching cubes via an appropriate library | Surface extraction, cleaning, decimation and mesh QA. |
| Database | PostgreSQL; SQLite for a single-user local prototype | Cases, series, jobs, segmentation and validation metadata. |
| Artifact store | Local filesystem for MVP; private object storage if hosted | Original scans, volume files, masks, meshes and reports. |

## 3. DICOM import and series grouping
Accept a directory or ZIP archive; reject path traversal, unsupported archive entries and unexpectedly large unpacked data.
Parse files defensively and capture parse errors without terminating the entire import unless the series cannot be recovered.
Group instances by StudyInstanceUID and SeriesInstanceUID, then check modality, image dimensions, orientation, pixel spacing, FrameOfReferenceUID and image type compatibility.
Exclude scouts/localizers and unsupported multi-frame objects from the simple single-frame CT path; route them to an explicit unsupported state.
Keep source files immutable. Store normalized metadata and a content hash for integrity checks.
## 4. Spatial geometry algorithm
For each image, read ImagePositionPatient, ImageOrientationPatient and PixelSpacing. The first two orientation direction-cosine triplets define the image-plane axes. Compute the plane normal from their cross product. Project each image position onto that normal and order slices by the scalar projection, after checking that their orientations are compatible. Do not use filename order or InstanceNumber as the primary spatial ordering key.
| Coordinate correctness<br>The DICOM Image Plane definition uses row/column direction cosines and pixel spacing in a specific order. Prefer a trusted imaging library for image geometry and test transforms with synthetic fixtures rather than re-implementing coordinate mapping from memory. |
|---|

| Metadata / condition | Engineering rule |
|---|---|
| ImagePositionPatient (0020,0032) | Use the physical position of the first transmitted voxel for each plane. |
| ImageOrientationPatient (0020,0037) | Validate row/column direction vectors; derive normal and verify orientation consistency. |
| PixelSpacing (0028,0030) | Use row spacing and column spacing as defined by DICOM; retain mm units. |
| SliceThickness (0018,0050) | Treat as nominal slice thickness, not automatically the slice-centre interval. |
| SpacingBetweenSlices (0018,0088) | Use as supporting metadata, then cross-check against actual position differences. |
| RescaleSlope / RescaleIntercept | Apply when required to map stored values to modality values, especially CT. |
| Missing/duplicate positions | Flag gaps/duplicates and require review or mark the series unsupported. |
| Non-uniform spacing | Preserve original positions; if resampling is needed, record target grid and transform. |
| Patient movement | Detect suspicious discontinuities. Registration must be explicit and evaluated, not automatic cosmetic correction. |

## 5. Volume reconstruction and resampling
Represent each image volume with array data plus origin, spacing, direction matrix, coordinate convention and value units.
Retain the original grid as the source of truth. Resample to a regular grid only if required by a downstream model or viewer.
Use interpolation appropriate to data type: linear or higher-order interpolation for continuous intensities, nearest-neighbour for label masks.
Record target spacing, interpolation method, crop/pad operations and any registration transform.
Visualize axial, coronal and sagittal planes and verify physical coordinates against the source metadata.
## 6. Segmentation pipeline
| Stage | Requirements |
|---|---|
| Preprocessing | Modality-specific; document CT windowing or intensity transforms; MRI must not assume CT units. |
| Baseline | Thresholding / region growing / connected components where suitable to the target organ. |
| AI inference | Model has a documented target anatomy, expected input spacing and intensity preprocessing. |
| Post-processing | Conservative hole/noise handling; do not remove small valid structures solely by size without a rationale. |
| Manual correction | Brush/erase and slice-level edits; preserve prediction and edited versions separately. |
| Output | Binary/labelmap volume with geometry identical to, or explicitly transformed from, the source grid. |

## 7. Mesh generation and mesh QA
Extract an isosurface from the selected label using marching cubes or an equivalent method with the correct physical transform.
Document whether vertices are stored in voxel coordinates or physical coordinates; exports intended for inspection must include correct scaling/orientation.
Optional mesh cleaning and smoothing must be configurable and must not overwrite the original mesh or mask.
Validate vertex/face counts, degenerate faces, connected components, surface area, enclosed volume and watertightness where relevant.
Use STL/OBJ for mesh exports; include a JSON sidecar for units, coordinate convention, origin/reference, source segmentation ID and processing settings.
## 8. API outline
| Method + route | Purpose | Expected response |
|---|---|---|
| POST /api/v1/cases | Create case shell | case_id and status |
| POST /api/v1/cases/{case_id}/imports | Upload or register DICOM archive | import_id and background job_id |
| GET /api/v1/imports/{import_id}/series | List parsed series and warnings | Series summaries and quality status |
| POST /api/v1/series/{series_id}/reconstruct | Reconstruct volume | job_id |
| POST /api/v1/series/{series_id}/segmentations | Run selected segmentation | job_id and model version |
| PATCH /api/v1/segmentations/{id} | Save edited segmentation revision | new revision ID |
| POST /api/v1/segmentations/{id}/mesh | Generate mesh | job_id |
| GET /api/v1/jobs/{job_id} | Poll job state/progress | status, progress, message, errors |
| GET /api/v1/artifacts/{artifact_id} | Download authorized artifact | file stream or signed URL |
| GET /api/v1/jobs/{job_id}/validation | Return QA report | metrics, geometry flags, runtime |

## 9. Job state model
| State | Meaning | Allowed next states |
|---|---|---|
| queued | Waiting for worker | running, cancelled |
| running | Processing in progress | succeeded, needs_review, failed, cancelled |
| needs_review | Completed with non-blocking QA warning | running after explicit retry/review, accepted, failed |
| succeeded | Output exists and required checks pass | superseded by a new version |
| failed | Processing stopped; error is recorded | queued after a corrected retry |
| cancelled | User cancelled job | queued for a new run |

## 10. Security and deployment
For the prototype, prefer local-only operation or a controlled environment with authentication and TLS if hosted.
Do not expose raw patient identifiers in browser URLs, logs, or filenames. De-identify inputs before use where feasible and lawful.
Validate archive paths and content types; enforce upload size and resource limits; scan or sandbox untrusted files where available.
Use an authorization check on every case/artifact access; avoid public static links to scan files.
Keep model files and inference dependencies versioned; pin library versions for reproducibility.
Separate API worker and compute worker processes; use a queue for long-running tasks and define retry/idempotency behavior.
## References and implementation resources
DICOM PS3.3, Image Plane Module — Standard definition for image position, orientation and pixel spacing. https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_C.7.6.2.html
3D Slicer documentation — Medical image visualization, DICOM, segmentation and model workflows. https://slicer.readthedocs.io/
MONAI documentation — Medical imaging AI and deep-learning framework. https://docs.monai.io/
MONAI Label documentation — AI-assisted annotation and interactive segmentation workflows. https://docs.monai.io/projects/label/en/latest/
Medical Segmentation Decathlon — Research benchmark datasets for medical image segmentation, including spleen CT. http://medicaldecathlon.com/