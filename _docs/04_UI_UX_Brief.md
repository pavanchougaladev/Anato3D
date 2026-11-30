DESIGN SPECIFICATION  |  ANATO3D
# UI/UX Design Brief
Design principles, navigation, imaging workspace, controls, states and accessibility.
|  |
|---|

| Version | 1.0 | Date | 15 October 2026 |
|---|---|---|---|
| Status | Prototype planning | Audience | Student / hackathon team |

## 1. Design intent
Design a focused medical-imaging workbench. Visual polish must not obscure anatomy, metadata, spatial measurements or processing warnings. Prefer dense but legible information, consistent units, explicit status and predictable interactions.
## 2. Design principles
Source-first review. The original image and segmentation must remain inspectable while viewing the 3D model.
Geometry transparency. Display spacing, orientation, coordinate reference and warnings close to the series context.
Reversible operations. Edits, smoothing and decimation should be undoable or versioned.
No false certainty. Distinguish automated predictions, user-approved masks and reference annotations.
Consistent physical units. Use mm, mm² and mm³ where appropriate; show the unit beside every measurement.
Progressive disclosure. Keep common tasks visible; put advanced reconstruction parameters behind an expandable panel.
## 3. Information architecture
| Navigation item | Contents |
|---|---|
| Projects | Recent cases, create project, status and last activity. |
| Import & Series | Upload, study/series selector, metadata and geometry quality report. |
| Viewer | Linked 2D planes, 3D model, source image overlay and coordinate cursor. |
| Segmentation | Label list, model selection, run inference, edit tools and revisions. |
| Mesh & Measurements | 3D rendering controls, mesh QA, volume/surface statistics. |
| Validation | Reference comparison, metrics, runtime and failure report. |
| Exports | STL/OBJ, NRRD/NIfTI, JSON report and package manifest. |
| Settings | Storage, model versions, processing defaults and access settings. |

## 4. Recommended screen layout
Use a three-region workspace: a left panel for study/series and segmentation layers; a central canvas for synchronized image planes and the 3D model; and a right inspector for geometry, selected object, measurements and QA. Keep a persistent top bar for project name, job state and export actions.
| Region | Primary controls | Behavior |
|---|---|---|
| Top bar | Project, series, processing state, save, export | Persistent, with visible unsaved changes and job status. |
| Left panel | Study/series tree; segment list; eye toggles | Selecting a series changes the active volume; toggling a layer updates 2D/3D consistently. |
| Main canvas | Axial, coronal, sagittal, 3D viewport | Resizable panes; linked crosshair; rotation/zoom in 3D. |
| Right inspector | Metadata, quality warnings, measurements, mesh options | Context-sensitive; show precise units and actionable warnings. |
| Bottom / status strip | Progress stage, elapsed time, current coordinate | Long-running jobs must not freeze viewer interaction. |

## 5. Required screens
| Screen | Required components | Empty/error/success states |
|---|---|---|
| Dashboard | Recent projects, create project, project status | Empty: import CTA; failure: retry/open details. |
| DICOM import | Drop area, folder/ZIP chooser, upload progress | Invalid archive, partial parse, upload complete. |
| Series inspection | Series table, metadata summary, slice count | No compatible series, warnings, selected series. |
| Geometry QA | Status summary, slice spacing plot, gap/orientation list | Passed, review required, blocked. |
| Viewer | Three orthogonal slices, crosshairs, window/level, 3D viewport | Loading, empty volume, unsupported rendering. |
| Segmentation editor | Label list, brush/erase, undo/redo, opacity | Inference running, editable, saved revision, model error. |
| Mesh inspection | 3D surface, measurement cards, mesh quality list | No mesh, invalid topology, mesh ready. |
| Validation/export | Metric table, reference selection, artifact list | No reference labels; metric unavailable; export success/failure. |

## 6. Interaction details
Crosshair movement in any slice updates all slice planes and reports the selected physical coordinate.
Zoom/pan should work independently per 2D viewport; optional linked zoom is a user-controlled mode.
Window/level presets should be modality-aware; CT presets must not be applied blindly to MRI.
3D layer visibility, opacity, color and selection should reflect the same labels used in the 2D overlay.
Manual segmentation changes need undo/redo, revision labeling and a clear save state.
Warnings must explain the condition, impact and next action instead of displaying only a generic red banner.
## 7. Visual style guide
| Token | Recommended value | Usage |
|---|---|---|
| Primary navy | #16324F | Application shell, headings and high-contrast labels. |
| Accent teal | #147D83 | Primary actions, active step and positive QA state. |
| Neutral canvas | #F4F7FA | Panels and app background. |
| Imaging canvas | #171A20 | Slice and 3D viewport background. |
| Warning amber | #A65D03 | Warnings requiring review. |
| Error red | #A62828 | Blocking error or failed processing state. |
| Typography | Aptos / system sans-serif | Use clear hierarchy; avoid thin fonts for metadata. |
| Spacing | 4 / 8 / 12 / 16 / 24 px scale | Consistent panel density and control gaps. |

## 8. Accessibility and safety UX
Do not encode status by color alone; include text and/or icon labels.
Ensure visible keyboard focus and keyboard access for navigation, layer toggles and dialogs.
Provide tooltips and accessible names for icon-only actions.
Use readable contrast and avoid tiny metadata labels in clinical-looking workspaces.
Confirm destructive actions such as deleting a case or replacing a segmentation revision.
Never label an unreviewed AI output as clinically approved or diagnosis-ready.
## 9. UI acceptance checklist
A user can identify the active case and series at all times.
The original scan and current segmentation can be compared without losing spatial position.
Every geometry warning has a readable explanation and a next action.
Job progress remains responsive while long processing runs.
Measurements always show units; exports include coordinate and processing metadata.
The interface distinguishes model prediction, manual edit and validated reference.