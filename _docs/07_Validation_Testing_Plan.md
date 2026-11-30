VERIFICATION SPECIFICATION  |  ANATO3D
# Validation and Testing Plan
Test strategy for DICOM geometry, segmentation, mesh integrity, performance, privacy and reproducibility.
|  |
|---|

| Version | 1.0 | Date | 15 October 2026 |
|---|---|---|---|
| Status | Prototype planning | Audience | Student / hackathon team |

## 1. Validation objective
Demonstrate that the pipeline constructs a physically consistent volume, identifies unsupported input conditions, preserves anatomy through segmentation and mesh conversion, and reports performance transparently. Separate geometric correctness, segmentation quality, surface fidelity and application performance because no single metric proves all four.
## 2. Test layers
| Layer | Test focus | Evidence |
|---|---|---|
| Unit | Metadata parsing, orientation vectors, position projections, units, metrics. | Automated unit-test results. |
| Geometry integration | DICOM series to volume, coordinate transforms and resampling. | Synthetic known-geometry fixtures and round-trip tolerances. |
| Segmentation | Predicted mask against reference annotation. | Dice, IoU, HD95, surface distance and volume error per case. |
| Mesh | Mask-to-surface alignment, topology and export/import. | Mesh QA report and geometry comparison. |
| Workflow | Import to validated export, failures and retries. | End-to-end smoke tests. |
| Performance | Runtime, peak memory, UI responsiveness and output size. | Machine-specific benchmark logs. |
| Privacy/security | File handling, authorization, logs and retention. | Security checklist and negative tests. |

## 3. Synthetic DICOM geometry test matrix
| ID | Fixture | Expected behavior | Severity |
|---|---|---|---|
| GEO-001 | Regular axial stack with known origin and spacing | Correct volume size, origin, directions and voxel spacing. | Blocker |
| GEO-002 | Files shuffled randomly | Physical slice order remains correct. | Blocker |
| GEO-003 | Filenames and InstanceNumber conflict with physical position | Use validated physical position rather than filename/order fields. | Blocker |
| GEO-004 | Oblique but consistent image planes | Geometry preserved within defined numeric tolerance. | Blocker |
| GEO-005 | Reversed acquisition order | Correctly ordered by physical projection, orientation remains valid. | Blocker |
| GEO-006 | Spacing differs from SliceThickness | Use actual positions for centre spacing; do not substitute thickness. | High |
| GEO-007 | Nonuniform slice position gaps | Gap detected and reported; no silent invented coordinates. | Blocker |
| GEO-008 | Duplicate positions | Duplicate flag and review/block status. | High |
| GEO-009 | Mixed orientation vectors or incompatible dimensions | Reject or split into separate series; do not merge silently. | Blocker |
| GEO-010 | Missing optional metadata | Use safe fallback only when supported and documented; otherwise block. | High |
| GEO-011 | Incorrect rescale slope/intercept handling | Expected modality-value conversion is verified. | High |
| GEO-012 | Resample continuous volume and labelmap | Intensity interpolation and nearest-neighbour labels are used appropriately. | High |

## 4. Segmentation evaluation
Evaluate on a held-out set of cases that is separated at patient level from training or model-selection data. Avoid selecting a threshold/model on the same cases used for the final reported metrics. State the target organ, modality, label definition, preprocessing, post-processing and exclusions.
| Metric | Definition / interpretation | Reporting unit |
|---|---|---|
| Dice | 2 × \|P ∩ G\| / (\|P\| + \|G\|); overlap between prediction and ground truth. | 0 to 1 |
| IoU | \|P ∩ G\| / \|P ∪ G\|; intersection relative to union. | 0 to 1 |
| HD95 | 95th percentile of symmetric surface distances; less sensitive to one extreme point than maximum Hausdorff distance. | mm |
| Average symmetric surface distance | Mean of distances from each surface to the other. | mm |
| Relative volume error | 100 × (predicted volume - reference volume) / reference volume. | % |
| Sensitivity / recall | TP / (TP + FN), useful for missed anatomical voxels. | 0 to 1 |
| Precision | TP / (TP + FP), useful for extra predicted voxels. | 0 to 1 |

| Metric caution<br>Metrics are undefined or unstable for some empty-reference/empty-prediction cases. Define the convention before testing, report such cases separately, and do not hide them in averages. |
|---|

## 5. Mesh validation tests
| ID | Test | Pass evidence |
|---|---|---|
| MESH-001 | Mesh generated from known synthetic object mask | Dimensions and volume consistent with expected geometry within declared tolerance. |
| MESH-002 | Compare mesh bounds to source segmentation bounds | Same coordinate frame, scale and orientation. |
| MESH-003 | Compare enclosed mesh volume to voxel-label volume | Relative error measured; target <5% only where achievable and documented. |
| MESH-004 | Thin/small structures after smoothing | No unacceptable loss relative to source labelmap; settings documented. |
| MESH-005 | Disconnected components | Component count reported; no automatic deletion of potentially valid anatomy. |
| MESH-006 | STL/OBJ export and reopen | Units/scale/orientation verified using sidecar and test viewer. |
| MESH-007 | Empty or invalid mask | Mesh job fails safely with actionable message. |

## 6. Performance and resource evaluation
| Measure | How to capture | Report context |
|---|---|---|
| Import time | Time archive scan, parse and series grouping separately. | Archive size, files, modality and error count. |
| Reconstruction time | Time volume assembly and any resampling separately. | Voxel dimensions, spacing and CPU/GPU. |
| Segmentation time | Measure preprocessing, inference and post-processing. | Model version, batch/patch settings and hardware. |
| Mesh time | Measure surface extraction, smoothing and export. | Mask voxel count, mesh vertex/face count. |
| Peak memory | Use OS/process telemetry or framework metrics. | RAM and GPU VRAM availability. |
| Viewer responsiveness | Manual or automated interaction checks on representative model sizes. | Browser, GPU and mesh detail level. |

## 7. Proposed engineering acceptance targets
The following are proposed targets for test planning, not achieved results. Tune them for the selected anatomy, acquisition and hardware; record any changes before the final evaluation run.
| Area | Proposed target | How to decide pass/fail |
|---|---|---|
| Spatial geometry | Known synthetic coordinate transforms stay within declared tolerance; aim for no more than one voxel after the tested round-trip. | Compare measured physical coordinates against fixture truth. |
| Slice ordering | All valid shuffled and reversed stacks reconstruct in correct physical order. | Automated test expected order vs generated volume. |
| Anomaly detection | All deliberately created gaps, duplicate positions and incompatible orientations are flagged. | Count detected test anomalies; no silent failures. |
| Segmentation | Report Dice, HD95 and volume error for every held-out case; set organ-specific acceptance only after baseline evaluation. | Publish per-case results and aggregate distribution. |
| Mesh fidelity | Aim for <5% volume deviation only where technically achievable; surface detail must also be reviewed. | Compare mesh volume and sampled surface distances to mask. |
| Export integrity | No scale/orientation changes after export/re-import. | Test bounding boxes and known distances. |
| Reproducibility | Same inputs/configuration yield consistent outputs within declared numerical tolerance. | Repeat jobs; compare masks, metrics and artifact metadata. |

## 8. Privacy and security tests
Attempt archive path traversal and malformed ZIP files; ensure extraction cannot write outside the intended storage root.
Verify that one user/session cannot retrieve another case or artifact without authorization.
Inspect logs, filenames, browser URLs and error messages for patient-identifying metadata.
Verify cleanup of temporary files after success, failure and cancellation.
Confirm source data and derived artifacts are deleted according to documented retention behavior when a case is deleted.
Test file-size limits, malformed DICOM handling and worker timeouts.
## 9. Validation report template
| Section | Required content |
|---|---|
| Dataset | Source, version/date, target anatomy, modality, number of cases, de-identification status. |
| Split | Training/validation/test strategy; patient-level separation; any exclusions and reasons. |
| Pipeline | Software versions, model weights/version, preprocessing, spacing, interpolation and mesh settings. |
| Geometry | Orientation/spacing summary, anomaly counts, synthetic fixture results and coordinate tolerance. |
| Segmentation | Per-case metrics, aggregate mean/median and spread, representative failures. |
| Mesh | Vertex/face counts, watertightness status, volume difference and observed surface defects. |
| Performance | CPU/GPU, RAM/VRAM, runtime by stage and input volume dimensions. |
| Limitations | Unsupported series, known failure modes, small-structure loss and generalization caveats. |
| Conclusion | What the evidence supports and what remains unvalidated. |

## 10. Reproducibility checklist
Version-control preprocessing code, pipeline config and tests.
Record source file hashes and model-weight provenance/license.
Save random seeds where applicable and document nondeterministic GPU operations.
Store raw per-case metrics rather than only an average score.
Keep failed cases and explain them in the report; do not omit them without a predefined exclusion rule.
## References and implementation resources
DICOM PS3.3, Image Plane Module — Standard definition for image position, orientation and pixel spacing. https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_C.7.6.2.html
3D Slicer documentation — Medical image visualization, DICOM, segmentation and model workflows. https://slicer.readthedocs.io/
MONAI documentation — Medical imaging AI and deep-learning framework. https://docs.monai.io/
MONAI Label documentation — AI-assisted annotation and interactive segmentation workflows. https://docs.monai.io/projects/label/en/latest/
Medical Segmentation Decathlon — Research benchmark datasets for medical image segmentation, including spleen CT. http://medicaldecathlon.com/