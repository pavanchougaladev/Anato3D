"""Job handlers: one function per job type, run by the worker.

Each handler receives a fresh DB session and the job row, records progress
and produces artifacts. Errors are converted into (error_code, summary) so the
job state machine records a failed state with a traceable reason.
"""

from __future__ import annotations

import logging
import time
import traceback
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import PIPELINE_VERSION
from backend.database.models import (
    Artifact,
    DicomInstance,
    ImportRecord,
    Measurement,
    Mesh,
    ProcessingJob,
    Segmentation,
    Series,
    Study,
    ValidationRun,
)
from backend.dicom.geometry import GeometryError
from backend.dicom.importer import (
    ArchiveSecurityError,
    group_series,
    import_archive,
    scan_files,
)
from backend.dicom.quality_checks import run_geometry_qa
from backend.evaluation.metrics import compute_metrics
from backend.evaluation.report import ValidationReport, runtime_environment
from backend.jobs import state_machine as sm
from backend.mesh.export import export_mesh
from backend.mesh.generate import MeshError, decimate_mesh, mask_to_mesh
from backend.mesh.validate import compute_qa
from backend.reconstruction.volume_builder import build_volume, load_volume, save_volume
from backend.segmentation import mask_io
from backend.segmentation.baseline import segment_organ, segment_threshold
from backend.segmentation.correction import apply_brush_strokes, cleanup_mask
from backend.segmentation.foundation import run_foundation_inference
from backend.segmentation.inference import ModelUnavailableError, run_inference
from backend.storage import (
    mesh_dir,
    new_id,
    report_dir,
    segmentation_dir,
    source_dir,
    volume_dir,
    write_json,
)

logger = logging.getLogger("anato3d.jobs")


@dataclass
class JobContext:
    """Everything a handler needs to do its work."""

    session: Session
    job: ProcessingJob
    case_id: str

    def update(self, progress: int, message: str | None = None) -> None:
        self.job.progress = max(0, min(100, int(progress)))
        if message:
            result = dict(self.job.result or {})
            result["stage"] = message
            self.job.result = result
        self.session.commit()

    def check_cancelled(self) -> None:
        self.session.refresh(self.job)
        if self.job.status == sm.STATE_CANCELLED:
            raise JobCancelled()


class JobCancelled(Exception):
    pass


def _transition(session: Session, job: ProcessingJob, target: str) -> None:
    sm.assert_transition(job.status, target)
    job.status = target
    if target == sm.STATE_RUNNING:
        job.started_at = job.started_at or _now()
    if target in (sm.STATE_SUCCEEDED, sm.STATE_FAILED, sm.STATE_NEEDS_REVIEW, sm.STATE_CANCELLED):
        job.finished_at = _now()
    session.commit()


def _now():
    from backend.database.models import utcnow

    return utcnow()


def _fail(ctx: JobContext, code: str, summary: str) -> None:
    ctx.job.error_code = code
    ctx.job.error_summary = summary
    _transition(ctx.session, ctx.job, sm.STATE_FAILED)


def _artifact(
    ctx: JobContext,
    *,
    kind: str,
    label: str,
    file_path: Path,
    content_type: str = "application/octet-stream",
) -> Artifact:
    art = Artifact(
        case_id=ctx.case_id,
        job_id=ctx.job.job_id,
        kind=kind,
        label=label,
        file_path=str(file_path),
        content_type=content_type,
        byte_size=file_path.stat().st_size if file_path.exists() else None,
    )
    ctx.session.add(art)
    ctx.session.commit()
    return art


def _load_series(ctx: JobContext) -> Series:
    series = ctx.session.get(Series, ctx.job.series_id)
    if series is None:
        raise LookupError(f"series {ctx.job.series_id} not found")
    return series


def handle_import(ctx: JobContext) -> None:
    """Parse an uploaded archive, group series, run geometry QA per series."""
    config = ctx.job.config or {}
    import_id = config.get("import_id")
    source_path = config.get("source_path")
    if not import_id or not source_path:
        _fail(ctx, "IMPORT_CONFIG", "import job missing import_id/source_path")
        return
    imp = ctx.session.get(ImportRecord, import_id)
    if imp is None:
        _fail(ctx, "IMPORT_NOT_FOUND", f"import record {import_id} not found")
        return

    try:
        src = Path(source_path)
        if src.is_dir():
            outcome = scan_files([p for p in src.rglob("*") if p.is_file()])
        else:
            dest = source_dir(ctx.case_id, import_id)
            outcome = import_archive(src.read_bytes(), dest, src.name)
    except ArchiveSecurityError as exc:
        _fail(ctx, "ARCHIVE_REJECTED", str(exc))
        imp.status = "rejected"
        imp.parse_errors = [{"error": str(exc)}]
        ctx.session.commit()
        return
    except Exception as exc:
        _fail(ctx, "IMPORT_FAILED", f"{type(exc).__name__}: {exc}")
        return

    ctx.update(30, "grouping series")
    groups, exclusions = group_series(outcome.instances)

    study_cache: dict[str, str] = {}
    series_ids: list[str] = []
    for group in groups:
        key = group.study_uid_hash
        study_id = study_cache.get(key)
        if study_id is None:
            study = Study(case_id=ctx.case_id, study_uid_hash=key)
            ctx.session.add(study)
            ctx.session.flush()
            study_id = study.study_id
            study_cache[key] = study_id
        series = Series(
            study_id=study_id,
            import_id=import_id,
            series_uid_hash=group.series_uid_hash,
            modality=group.modality,
            slice_count=len(group.instances),
            rows_count=group.instances[0].rows if group.instances else None,
            columns_count=group.instances[0].columns if group.instances else None,
        )
        ctx.session.add(series)
        ctx.session.flush()
        series_ids.append(series.series_id)

        dest = source_dir(ctx.case_id, import_id) / series.series_id
        seen_hashes: set[str] = set()
        for inst in group.instances:
            file_hash = _hash_file(inst.path)
            if file_hash in seen_hashes:
                # Byte-identical file already registered for this series; QA
                # flags the duplicate position separately.
                continue
            seen_hashes.add(file_hash)
            target = dest / inst.path.name
            dest.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                target.write_bytes(inst.path.read_bytes())
            ctx.session.add(
                DicomInstance(
                    series_id=series.series_id,
                    sop_uid_hash=inst.sop_uid_hash,
                    file_hash=file_hash,
                    file_path=str(target),
                    position_xyz=list(inst.position) if inst.position else None,
                    orientation=list(inst.orientation) if inst.orientation else None,
                    pixel_spacing=list(inst.pixel_spacing) if inst.pixel_spacing else None,
                    instance_number=inst.instance_number,
                )
            )
        # Geometry QA immediately at import time (flow step 4).
        qa = run_geometry_qa(group.instances)
        series.geometry_status = qa.status
        series.geometry_report = qa.to_dict()
        report_path = report_dir(ctx.case_id, ctx.job.job_id) / f"geometry_qa_{series.series_id}.json"
        write_json(report_path, qa.to_dict())
        ctx.session.commit()

    ctx.update(80, "finalizing import")
    imp.status = "completed"
    imp.file_count = outcome.file_count
    imp.error_count = len(outcome.parse_errors)
    errors = list(outcome.parse_errors)
    errors.extend({"skipped": item} for item in outcome.skipped)
    if exclusions:
        errors.extend({"excluded": item} for item in exclusions)
    imp.parse_errors = errors
    ctx.session.commit()

    result = {
        "series_ids": series_ids,
        "file_count": outcome.file_count,
        "parse_error_count": len(outcome.parse_errors),
        "skipped_count": len(outcome.skipped),
        "excluded_count": len(exclusions),
    }
    ctx.job.result = result
    _transition(ctx.session, ctx.job, sm.STATE_SUCCEEDED)


def _hash_file(path: Path) -> str:
    from backend.storage import sha256_file

    return sha256_file(path)


def handle_reconstruct(ctx: JobContext) -> None:
    """Build the volume, persist data + geometry sidecar, record artifacts."""
    try:
        series = _load_series(ctx)
    except LookupError as exc:
        _fail(ctx, "SERIES_NOT_FOUND", str(exc))
        return

    if series.geometry_status == "blocked":
        _fail(
            ctx,
            "GEOMETRY_BLOCKED",
            "series geometry QA is blocked; reconstruction refused "
            "(fix the reported geometry issues or split the series first)",
        )
        return

    allow_warnings = bool((ctx.job.config or {}).get("allow_warnings", False))
    override_reason = (ctx.job.config or {}).get("override_reason") or ""
    if series.geometry_status == "warning" and not allow_warnings:
        _fail(
            ctx,
            "GEOMETRY_REVIEW_REQUIRED",
            "geometry QA reports warnings; rerun with allow_warnings=true and a "
            "documented override_reason to proceed",
        )
        return

    rows = ctx.session.execute(
        select(DicomInstance).where(DicomInstance.series_id == series.series_id)
    ).scalars().all()
    from backend.dicom.metadata import parse_instance

    instances = [parse_instance(Path(r.file_path)) for r in rows]
    ctx.update(20, "building volume")
    try:
        volume = build_volume(instances)
    except GeometryError as exc:
        _fail(ctx, "RECONSTRUCTION_FAILED", str(exc))
        return

    ctx.update(60, "saving volume")
    vol_id = new_id()
    out = volume_dir(ctx.case_id, vol_id)
    paths = save_volume(volume, out)
    series.volume_path = str(out)

    if series.geometry_status == "warning":
        _transition(ctx.session, ctx.job, sm.STATE_NEEDS_REVIEW)
    else:
        _transition(ctx.session, ctx.job, sm.STATE_SUCCEEDED)

    _artifact(
        ctx,
        kind="volume",
        label="Reconstructed volume (npz)",
        file_path=paths["data_path"],
        content_type="application/octet-stream",
    )
    _artifact(
        ctx,
        kind="geometry_sidecar",
        label="Volume geometry sidecar (json)",
        file_path=paths["sidecar_path"],
        content_type="application/json",
    )
    report_path = report_dir(ctx.case_id, ctx.job.job_id) / "geometry_qa.json"
    write_json(report_path, series.geometry_report)
    _artifact(
        ctx,
        kind="geometry_report",
        label="Geometry QA report (json)",
        file_path=report_path,
        content_type="application/json",
    )
    ctx.job.result = {
        "volume_id": vol_id,
        "volume_path": str(out),
        "shape_ksji": list(volume.data.shape),
        "geometry": volume.geometry,
        "value_units": volume.value_units,
        "geometry_status": series.geometry_status,
        "override_reason": override_reason or None,
    }


def handle_segment(ctx: JobContext) -> None:
    """Run baseline or model inference; save mask revision 1 with provenance."""
    config = ctx.job.config or {}
    method = config.get("method", "baseline")
    organ = config.get("organ", "spleen")

    try:
        series = _load_series(ctx)
    except LookupError as exc:
        _fail(ctx, "SERIES_NOT_FOUND", str(exc))
        return
    if not series.volume_path:
        _fail(ctx, "NO_VOLUME", "series has no reconstructed volume; run reconstruction first")
        return

    ctx.update(15, "loading volume")
    try:
        data, sidecar = load_volume(series.volume_path)
    except (FileNotFoundError, KeyError, OSError) as exc:
        _fail(ctx, "VOLUME_LOAD_FAILED", f"cannot load volume: {exc}")
        return

    geometry = sidecar["geometry"]
    value_units = sidecar.get("value_units", "HU")

    if method == "baseline":
        ctx.update(40, "running baseline segmentation")
        try:
            if organ in ("spleen", "liver"):
                result = segment_organ(data, organ, value_units=value_units)
            else:
                window = tuple(config.get("window_hu", (-100.0, 300.0)))
                result = segment_threshold(
                    data, window_hu=window, value_units=value_units, organ=None
                )
        except ValueError as exc:
            _fail(ctx, "SEGMENTATION_CONFIG", str(exc))
            return
        mask = result.mask
        method_name = result.method
        model_version = result.model_version
        parameters = result.parameters
    else:
        model_id = config.get("model_id")
        model_path = config.get("model_path")
        if model_id:
            # Foundation model path: vista3d | nv-segment-ct | monai-physio.
            ctx.update(40, f"running {model_id} inference")
            try:
                mask, provenance = run_foundation_inference(
                    data,
                    geometry,
                    model_id,
                    class_index=config.get("class_index"),
                    window_hu=tuple(config.get("window_hu", (-100.0, 300.0))),
                )
            except ModelUnavailableError as exc:
                _fail(ctx, "MODEL_UNAVAILABLE", str(exc))
                return
            except ValueError as exc:
                _fail(ctx, "SEGMENTATION_CONFIG", str(exc))
                return
            method_name = "ai_inference"
            model_version = provenance.get("model_sha256", "unknown")[:12]
            parameters = provenance
        elif model_path:
            # Verify model file exists before proceeding
            if not Path(model_path).exists():
                _fail(
                    ctx,
                    "MODEL_UNAVAILABLE",
                    f"model file not found: {model_path}; download weights and place them under models/"
                )
                return
            ctx.update(40, "running model inference")
            try:
                mask, provenance = run_inference(data, geometry, Path(model_path))
            except ModelUnavailableError as exc:
                _fail(ctx, "MODEL_UNAVAILABLE", str(exc))
                return
            method_name = "ai_inference"
            model_version = provenance.get("model_sha256", "unknown")[:12]
            parameters = provenance
        else:
            _fail(
                ctx,
                "MODEL_UNAVAILABLE",
                "no model configured for method 'ai'; pass model_id (vista3d, "
                "nv-segment-ct or monai-physio), register a TorchScript model "
                "under models/, or use method 'baseline'",
            )
            return

    ctx.update(75, "saving mask")
    seg_id = new_id()
    out = segmentation_dir(ctx.case_id, seg_id)
    spacing = geometry.get("spacing_xyz_mm", [1.0, 1.0, 1.0])
    voxel_volume = float(spacing[0] * spacing[1] * spacing[2])
    voxels = int(mask.sum())
    paths = mask_io.write_mask_with_sidecar(
        mask,
        out,
        geometry=geometry,
        metadata={
            "segmentation_id": seg_id,
            "label_name": organ,
            "method": method_name,
            "model_version": model_version,
            "parameters": parameters,
            "revision": 1,
            "job_id": ctx.job.job_id,
            "pipeline_version": PIPELINE_VERSION,
            "provenance": "automated prediction (not user-approved)",
        },
    )
    seg = Segmentation(
        segmentation_id=seg_id,
        job_id=ctx.job.job_id,
        series_id=series.series_id,
        label_name=organ,
        method=method_name,
        revision=1,
        mask_path=str(out),
        volume_mm3=voxels * voxel_volume,
        geometry_json=geometry,
    )
    ctx.session.add(seg)
    for name, value, unit in (
        ("volume", voxels * voxel_volume, "mm^3"),
        ("voxel_count", float(voxels), "count"),
    ):
        ctx.session.add(
            Measurement(
                segmentation_id=seg_id,
                measurement_name=name,
                value=float(value),
                unit=unit,
                method=method_name,
            )
        )
    ctx.session.commit()

    _artifact(
        ctx,
        kind="segmentation_mask",
        label=f"{organ} mask rev1 (nrrd)",
        file_path=paths["mask_path"],
        content_type="application/octet-stream",
    )
    _artifact(
        ctx,
        kind="segmentation_sidecar",
        label=f"{organ} mask metadata rev1 (json)",
        file_path=paths["sidecar_path"],
        content_type="application/json",
    )
    ctx.job.result = {
        "segmentation_id": seg_id,
        "label_name": organ,
        "revision": 1,
        "method": method_name,
        "model_version": model_version,
        "model_id": config.get("model_id"),
        "class_index": config.get("class_index"),
        "volume_mm3": voxels * voxel_volume,
        "voxel_count": voxels,
    }
    _transition(ctx.session, ctx.job, sm.STATE_SUCCEEDED)


def handle_mesh(ctx: JobContext) -> None:
    """Extract a surface from the accepted segmentation and run mesh QA."""
    config = ctx.job.config or {}
    segmentation_id = config.get("segmentation_id")
    if not segmentation_id:
        _fail(ctx, "MESH_CONFIG", "mesh job missing segmentation_id")
        return
    seg = ctx.session.get(Segmentation, segmentation_id)
    if seg is None:
        _fail(ctx, "SEGMENTATION_NOT_FOUND", f"segmentation {segmentation_id} not found")
        return

    ctx.update(15, "loading mask")
    try:
        mask = mask_io.load_mask(seg.mask_path)
    except Exception as exc:
        _fail(ctx, "MASK_LOAD_FAILED", f"cannot load mask: {exc}")
        return

    smoothing_iterations = int(config.get("smoothing_iterations", 20))
    decimation = float(config.get("decimation", 0.0))
    surface_closing_mm = float(config.get("surface_closing_mm", 5.0))
    surface_smoothing_mm = float(config.get("surface_smoothing_mm", 2.4))
    ctx.update(35, "extracting surface")
    # Fill holes and clean up the mask to produce a watertight mesh.
    # This reduces connected components and makes the surface closed.
    mask = cleanup_mask(mask, fill_holes=True, min_voxels=0)
    try:
        mesh = mask_to_mesh(
            mask,
            seg.geometry_json,
            smoothing_iterations=smoothing_iterations,
            surface_closing_mm=surface_closing_mm,
            surface_smoothing_mm=surface_smoothing_mm,
        )
    except MeshError as exc:
        _fail(ctx, "MESH_FAILED", str(exc))
        return

    ctx.update(60, "running mesh QA")
    qa = compute_qa(mesh)
    if mesh.settings.get("padding_voxels"):
        qa.warnings.append(
            "source mask filled the entire volume; the extracted surface is the "
            "volume boundary — resegment to obtain an anatomical surface"
        )
    closing_added = float(mesh.settings.get("surface_closing_added_pct") or 0.0)
    if closing_added >= 1.0:
        qa.warnings.append(
            f"surface closing ({mesh.settings.get('surface_closing_mm')} mm) bridged "
            f"gaps thinner than twice that radius, adding {closing_added:.1f}% to the "
            "mask volume — set surface_closing_mm=0 for the unmodified mask surface"
        )

    formats = tuple(config.get("formats", ["stl"]))
    mesh_id = new_id()
    out = mesh_dir(ctx.case_id, mesh_id)
    paths = export_mesh(
        mesh,
        out,
        mesh_id=mesh_id,
        segmentation_id=segmentation_id,
        source_mask_path=seg.mask_path,
        job_id=ctx.job.job_id,
        formats=formats,
    )

    viewer_path: str | None = None
    if decimation > 0:
        lod = decimate_mesh(mesh, decimation)
        lod_paths = export_mesh(
            lod,
            out / "viewer_lod",
            mesh_id=f"{mesh_id}-lod",
            segmentation_id=segmentation_id,
            source_mask_path=seg.mask_path,
            job_id=ctx.job.job_id,
            formats=formats,
        )
        # Point at the decimated file itself, not its directory.
        viewer_path = lod_paths.get("stl") or lod_paths.get("obj")

    record = Mesh(
        mesh_id=mesh_id,
        segmentation_id=segmentation_id,
        format="+".join(formats),
        file_path=str(paths.get("stl") or paths.get("obj")),
        viewer_path=viewer_path,
        vertex_count=qa.vertex_count,
        face_count=qa.face_count,
        watertight=qa.watertight,
        mesh_volume_mm3=qa.volume_mm3,
        qa_report=qa.to_dict(),
        settings=mesh.settings,
    )
    ctx.session.add(record)

    spacing = seg.geometry_json.get("spacing_xyz_mm", [1.0, 1.0, 1.0])
    voxel_volume = float(spacing[0] * spacing[1] * spacing[2])
    # Compare against the mask the surface was actually built from (closing may
    # have filled thin gaps), otherwise the deviation metric reports the effect
    # of the reconstruction settings instead of a meshing error.
    surface_voxels = int(mesh.settings.get("surface_mask_voxels") or mask.sum())
    voxel_vol_mm3 = surface_voxels * voxel_volume
    for name, value, unit in (
        ("mesh_volume", qa.volume_mm3, "mm^3"),
        ("surface_area", qa.surface_area_mm2, "mm^2"),
        ("volume_deviation_pct",
         (100.0 * (qa.volume_mm3 - voxel_vol_mm3) / voxel_vol_mm3) if voxel_vol_mm3 else 0.0,
         "%"),
    ):
        ctx.session.add(
            Measurement(
                segmentation_id=segmentation_id,
                measurement_name=name,
                value=float(value),
                unit=unit,
                method="marching_cubes",
            )
        )
    ctx.session.commit()

    for kind, path_str in paths.items():
        _artifact(
            ctx,
            kind=f"mesh_{kind}",
            label=f"mesh {kind.upper()}",
            file_path=Path(path_str),
            content_type="application/json" if kind == "sidecar" else "application/octet-stream",
        )
    ctx.job.result = {
        "mesh_id": mesh_id,
        "segmentation_id": segmentation_id,
        "qa": qa.to_dict(),
        "settings": mesh.settings,
        "voxel_volume_mm3_reference": voxel_vol_mm3,
    }
    # Mesh QA problems are non-blocking warnings; empty/failed surfaces already
    # raised MeshError above.
    _transition(ctx.session, ctx.job, sm.STATE_SUCCEEDED)


def handle_validate(ctx: JobContext) -> None:
    """Compare a segmentation against a reference mask and record metrics."""
    config = ctx.job.config or {}
    segmentation_id = config.get("segmentation_id")
    reference_path = config.get("reference_mask_path")
    reference_id = config.get("reference_id") or "external_reference"
    if not segmentation_id or not reference_path:
        _fail(
            ctx,
            "VALIDATION_CONFIG",
            "validation requires segmentation_id and reference_mask_path",
        )
        return
    seg = ctx.session.get(Segmentation, segmentation_id)
    if seg is None:
        _fail(ctx, "SEGMENTATION_NOT_FOUND", f"segmentation {segmentation_id} not found")
        return

    ctx.update(20, "loading masks")
    try:
        pred = mask_io.load_mask(seg.mask_path)
        ref = mask_io.read_nrrd(Path(reference_path))
    except Exception as exc:
        _fail(ctx, "VALIDATION_INPUT", f"cannot load masks: {exc}")
        return

    ctx.update(55, "computing metrics")
    spacing = seg.geometry_json.get("spacing_xyz_mm", [1.0, 1.0, 1.0])
    started = time.perf_counter()
    try:
        metrics = compute_metrics(
            pred,
            ref,
            # geometry spacing is (x, y, z); metrics expect (z, y, x).
            spacing_xyz_mm=(spacing[2], spacing[1], spacing[0]),
        )
    except ValueError as exc:
        _fail(ctx, "VALIDATION_INPUT", str(exc))
        return
    runtime = time.perf_counter() - started

    ctx.update(80, "writing report")
    report = ValidationReport(
        dataset={
            "reference_id": reference_id,
            "source": "user-provided reference mask",
            "target_organ": seg.label_name,
            "modality": seg.geometry_json.get("modality", "CT"),
        },
        split={"strategy": "single-case comparison", "note": "held-out split managed by caller"},
        pipeline={
            "segmentation_method": seg.method,
            "segmentation_revision": seg.revision,
            "pipeline_version": PIPELINE_VERSION,
            "runtime": runtime_environment(),
        },
        segmentation={
            "per_case": {reference_id: metrics.to_dict()},
            "edge_case_convention": (
                "both empty = perfect agreement; one empty = worst case with "
                "undefined surface metrics reported separately"
            ),
        },
        performance={"metric_runtime_seconds": runtime},
        limitations=[
            "Single-case comparison; aggregate statistics require a held-out cohort.",
            "Research prototype; not clinically validated.",
        ],
        measured=True,
    )
    report_path = report_dir(ctx.case_id, ctx.job.job_id) / "validation_report.json"
    write_json(report_path, report.finalize())

    run = ValidationRun(
        job_id=ctx.job.job_id,
        reference_id=reference_id,
        dice_score=metrics.dice,
        iou_score=metrics.iou,
        hd95_mm=metrics.hd95_mm,
        average_surface_distance_mm=metrics.average_surface_distance_mm,
        volume_error_pct=metrics.volume_error_pct,
        runtime_seconds=runtime,
        report_path=str(report_path),
        metrics_json=metrics.to_dict(),
    )
    ctx.session.add(run)
    ctx.session.commit()

    _artifact(
        ctx,
        kind="validation_report",
        label="Validation report (json)",
        file_path=report_path,
        content_type="application/json",
    )
    ctx.job.result = {
        "validation_id": run.validation_id,
        "metrics": metrics.to_dict(),
        "report_path": str(report_path),
        "runtime_seconds": runtime,
    }
    _transition(ctx.session, ctx.job, sm.STATE_SUCCEEDED)


def handle_edit(ctx: JobContext) -> None:
    """Apply manual brush/erase strokes; create a new mask revision."""
    config = ctx.job.config or {}
    segmentation_id = config.get("segmentation_id")
    strokes = config.get("strokes") or []
    if not segmentation_id:
        _fail(ctx, "EDIT_CONFIG", "edit job missing segmentation_id")
        return
    base = ctx.session.get(Segmentation, segmentation_id)
    if base is None:
        _fail(ctx, "SEGMENTATION_NOT_FOUND", f"segmentation {segmentation_id} not found")
        return

    ctx.update(20, "loading mask")
    try:
        mask = mask_io.load_mask(base.mask_path)
    except Exception as exc:
        _fail(ctx, "MASK_LOAD_FAILED", str(exc))
        return

    ctx.update(50, "applying strokes")
    try:
        edited = apply_brush_strokes(mask, strokes)
    except Exception as exc:
        _fail(ctx, "EDIT_REJECTED", str(exc))
        return

    existing = ctx.session.execute(
        select(Segmentation).where(
            Segmentation.job_id == base.job_id,
            Segmentation.label_name == base.label_name,
        )
    ).scalars().all()
    next_revision = max((s.revision for s in existing), default=0) + 1

    seg_id = new_id()
    out = segmentation_dir(ctx.case_id, seg_id)
    spacing = base.geometry_json.get("spacing_xyz_mm", [1.0, 1.0, 1.0])
    voxel_volume = float(spacing[0] * spacing[1] * spacing[2])
    voxels = int(edited.sum())
    paths = mask_io.write_mask_with_sidecar(
        edited,
        out,
        geometry=base.geometry_json,
        metadata={
            "segmentation_id": seg_id,
            "label_name": base.label_name,
            "method": "manual_correction",
            "revision": next_revision,
            "derived_from_segmentation_id": segmentation_id,
            "derived_from_revision": base.revision,
            "stroke_count": len(strokes),
            "job_id": ctx.job.job_id,
            "provenance": "user-edited revision (original prediction preserved)",
        },
    )
    seg = Segmentation(
        segmentation_id=seg_id,
        job_id=base.job_id,
        series_id=base.series_id,
        label_name=base.label_name,
        method="manual_correction",
        revision=next_revision,
        mask_path=str(out),
        source_segmentation_id=segmentation_id,
        volume_mm3=voxels * voxel_volume,
        geometry_json=base.geometry_json,
    )
    ctx.session.add(seg)
    ctx.session.add(
        Measurement(
            segmentation_id=seg_id,
            measurement_name="volume",
            value=float(voxels * voxel_volume),
            unit="mm^3",
            method="manual_correction",
        )
    )
    ctx.session.add(
        Measurement(
            segmentation_id=seg_id,
            measurement_name="voxel_count",
            value=float(voxels),
            unit="count",
            method="manual_correction",
        )
    )
    ctx.session.commit()

    _artifact(
        ctx,
        kind="segmentation_mask",
        label=f"{base.label_name} mask rev{next_revision} (nrrd)",
        file_path=paths["mask_path"],
        content_type="application/octet-stream",
    )
    ctx.job.result = {
        "segmentation_id": seg_id,
        "revision": next_revision,
        "derived_from": segmentation_id,
        "voxel_count": voxels,
        "volume_mm3": voxels * voxel_volume,
    }
    _transition(ctx.session, ctx.job, sm.STATE_SUCCEEDED)


HANDLERS = {
    "import": handle_import,
    "reconstruct": handle_reconstruct,
    "segment": handle_segment,
    "mesh": handle_mesh,
    "validate": handle_validate,
    "edit": handle_edit,
}


def run_job(ctx: JobContext) -> None:
    """Execute one queued job with error capture and state transitions."""
    handler = HANDLERS.get(ctx.job.job_type)
    if handler is None:
        ctx.job.error_code = "UNKNOWN_JOB_TYPE"
        ctx.job.error_summary = f"no handler for job type {ctx.job.job_type!r}"
        _transition(ctx.session, ctx.job, sm.STATE_FAILED)
        return
    if ctx.job.status == sm.STATE_QUEUED:
        # Standalone execution path; the worker already claimed the job.
        _transition(ctx.session, ctx.job, sm.STATE_RUNNING)
    try:
        handler(ctx)
    except JobCancelled:
        ctx.session.refresh(ctx.job)
        if ctx.job.status != sm.STATE_CANCELLED:
            _transition(ctx.session, ctx.job, sm.STATE_CANCELLED)
    except Exception as exc:  # noqa: BLE001 - boundary: record and mark failed
        logger.error("job %s failed: %s\n%s", ctx.job.job_id, exc, traceback.format_exc())
        ctx.job.error_code = type(exc).__name__.upper()
        ctx.job.error_summary = f"{type(exc).__name__}: {exc}"
        try:
            _transition(ctx.session, ctx.job, sm.STATE_FAILED)
        except sm.InvalidTransition:
            ctx.session.rollback()
