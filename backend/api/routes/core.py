"""Routes: cases, imports, series, jobs, segmentations, artifacts, validation.

Implements the TRD section 8 API outline plus supporting reads the UI needs.
All job-producing endpoints enqueue a processing_jobs row (state machine
queued -> running -> ...) and return immediately with a job_id.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select

from backend.api.deps import DbSession, audit, require_api_key
from backend.api.schemas.common import (
    ArtifactOut,
    AuditEventOut,
    CaseCreate,
    CaseOut,
    EditRequest,
    ImportOut,
    JobCreated,
    JobOut,
    MeshOut,
    MeshRequest,
    MeasurementOut,
    ModelInfoOut,
    ReconstructRequest,
    SegmentRequest,
    SegmentationOut,
    SeriesDetailOut,
    ValidateRequest,
    ValidationOut,
    VolumeGeometryOut,
)
from backend.config import PIPELINE_VERSION, get_settings
from backend.database.models import (
    Artifact,
    AuditEvent,
    Case,
    ImportRecord,
    Measurement,
    Mesh,
    ProcessingJob,
    Segmentation,
    Series,
    Study,
    ValidationRun,
)
from backend.dicom.quality_checks import run_geometry_qa
from backend.dicom.metadata import parse_instance
from backend.jobs import state_machine as sm
from backend.reconstruction.volume_builder import load_volume
from backend.segmentation import mask_io
from backend.segmentation.inference import discover_models

# Every v1 route goes through the optional API-key guard (TRD section 10).
router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_api_key)])

# --------------------------------------------------------------------------
# Cases
# --------------------------------------------------------------------------


@router.post("/cases", response_model=CaseOut, status_code=status.HTTP_201_CREATED)
def create_case(payload: CaseCreate, session: DbSession) -> Case:
    case = Case(
        display_name=payload.display_name.strip(),
        anonymization_status=payload.anonymization_status,
    )
    session.add(case)
    session.commit()
    audit(session, case.case_id, "case.create", {"display_name": case.display_name})
    return case


@router.get("/cases", response_model=list[CaseOut])
def list_cases(session: DbSession) -> list[Case]:
    return list(session.execute(select(Case).order_by(Case.created_at.desc())).scalars())


@router.get("/cases/{case_id}", response_model=CaseOut)
def get_case(case_id: str, session: DbSession) -> Case:
    case = session.get(Case, case_id)
    if case is None:
        raise HTTPException(404, "case not found")
    return case


@router.get("/cases/{case_id}/series", response_model=list[SeriesDetailOut])
def case_series(case_id: str, session: DbSession) -> list[SeriesDetailOut]:
    """All series imported into a case (across studies/imports)."""
    if session.get(Case, case_id) is None:
        raise HTTPException(404, "case not found")
    rows = (
        session.execute(
            select(Series)
            .join(Study, Series.study_id == Study.study_id)
            .where(Study.case_id == case_id)
            .order_by(Series.created_at)
        )
        .scalars()
        .all()
    )
    return [SeriesDetailOut.model_validate(s) for s in rows]


@router.get("/cases/{case_id}/audit", response_model=list[AuditEventOut])
def case_audit(case_id: str, session: DbSession) -> list[AuditEvent]:
    if session.get(Case, case_id) is None:
        raise HTTPException(404, "case not found")
    return list(
        session.execute(
            select(AuditEvent).where(AuditEvent.case_id == case_id).order_by(AuditEvent.timestamp)
        ).scalars()
    )


@router.delete("/cases/{case_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_case(case_id: str, session: DbSession) -> Response:
    case = session.get(Case, case_id)
    if case is None:
        raise HTTPException(404, "case not found")
    # Coordinate DB deletion with artifact removal (doc 05 section 6).
    settings = get_settings()
    case_dir = settings.storage_root / "cases" / case_id
    import shutil

    if case_dir.exists():
        shutil.rmtree(case_dir, ignore_errors=True)
    session.delete(case)
    session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------------------
# Imports
# --------------------------------------------------------------------------


@router.post(
    "/cases/{case_id}/imports",
    response_model=JobCreated,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_import(
    case_id: str,
    session: DbSession,
    file: Annotated[UploadFile, File(...)],
) -> JobCreated:
    case = session.get(Case, case_id)
    if case is None:
        raise HTTPException(404, "case not found")
    settings = get_settings()
    data = await file.read()
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(413, "upload exceeds the configured size limit")

    source_name = file.filename or "upload.zip"
    imp = ImportRecord(case_id=case_id, source_name=source_name, status="queued")
    session.add(imp)
    session.commit()

    # Stage the upload where the worker can read it; path is server-generated.
    staging = settings.storage_root / "cases" / case_id / "uploads"
    staging.mkdir(parents=True, exist_ok=True)
    staged = staging / f"{imp.import_id}.upload"
    staged.write_bytes(data)

    job = ProcessingJob(
        series_id=None,  # import jobs precede any series
        case_id=case_id,
        job_type="import",
        pipeline_version=PIPELINE_VERSION,
        status=sm.STATE_QUEUED,
        config={"import_id": imp.import_id, "source_path": str(staged)},
    )
    session.add(job)
    audit(session, case_id, "import.upload", {"import_id": imp.import_id, "source_name": source_name})
    session.commit()
    return JobCreated(job_id=job.job_id, status=job.status)


@router.get("/imports/{import_id}", response_model=ImportOut)
def get_import(import_id: str, session: DbSession) -> ImportRecord:
    imp = session.get(ImportRecord, import_id)
    if imp is None:
        raise HTTPException(404, "import not found")
    return imp


@router.get("/imports/{import_id}/series", response_model=list[SeriesDetailOut])
def import_series(import_id: str, session: DbSession) -> list[SeriesDetailOut]:
    imp = session.get(ImportRecord, import_id)
    if imp is None:
        raise HTTPException(404, "import not found")
    rows = session.execute(
        select(Series).where(Series.import_id == import_id).order_by(Series.created_at)
    ).scalars().all()
    return [SeriesDetailOut.model_validate(s) for s in rows]


# --------------------------------------------------------------------------
# Series + geometry QA
# --------------------------------------------------------------------------


@router.get("/series/{series_id}", response_model=SeriesDetailOut)
def get_series(series_id: str, session: DbSession) -> SeriesDetailOut:
    series = session.get(Series, series_id)
    if series is None:
        raise HTTPException(404, "series not found")
    return SeriesDetailOut.model_validate(series)


@router.get("/series/{series_id}/quality", response_model=dict)
def series_quality(series_id: str, session: DbSession) -> dict:
    series = session.get(Series, series_id)
    if series is None:
        raise HTTPException(404, "series not found")
    return series.geometry_report or {"status": series.geometry_status, "checks": []}


@router.post("/series/{series_id}/quality", response_model=dict)
def rerun_quality(series_id: str, session: DbSession) -> dict:
    """Re-run geometry QA from the stored instances without re-uploading."""
    series = session.get(Series, series_id)
    if series is None:
        raise HTTPException(404, "series not found")
    from backend.database.models import DicomInstance

    rows = session.execute(
        select(DicomInstance).where(DicomInstance.series_id == series_id)
    ).scalars().all()
    try:
        instances = [parse_instance(Path(r.file_path)) for r in rows]
    except Exception as exc:
        raise HTTPException(422, f"cannot reparse instances: {exc}") from exc
    qa = run_geometry_qa(instances)
    series.geometry_status = qa.status
    series.geometry_report = qa.to_dict()
    session.commit()
    return qa.to_dict()


@router.get("/series/{series_id}/volume", response_model=VolumeGeometryOut)
def series_volume(series_id: str, session: DbSession) -> VolumeGeometryOut:
    series = session.get(Series, series_id)
    if series is None:
        raise HTTPException(404, "series not found")
    if not series.volume_path:
        raise HTTPException(404, "series has no reconstructed volume yet")
    try:
        data, sidecar = load_volume(series.volume_path)
    except (FileNotFoundError, KeyError, OSError) as exc:
        raise HTTPException(409, f"volume unavailable: {exc}") from exc
    return VolumeGeometryOut(
        shape_ksji=list(data.shape),
        geometry=sidecar["geometry"],
        modality=sidecar.get("modality", "unknown"),
        value_units=sidecar.get("value_units", "arbitrary"),
        slice_count=int(data.shape[0]),
    )


@router.post(
    "/series/{series_id}/reconstruct",
    response_model=JobCreated,
    status_code=status.HTTP_202_ACCEPTED,
)
def reconstruct(series_id: str, payload: ReconstructRequest, session: DbSession) -> JobCreated:
    series = session.get(Series, series_id)
    if series is None:
        raise HTTPException(404, "series not found")
    job = ProcessingJob(
        series_id=series_id,
        case_id=_case_id_for_series(session, series),
        job_type="reconstruct",
        pipeline_version=PIPELINE_VERSION,
        status=sm.STATE_QUEUED,
        config={
            "allow_warnings": payload.allow_warnings,
            "override_reason": payload.override_reason,
        },
    )
    session.add(job)
    session.commit()
    return JobCreated(job_id=job.job_id, status=job.status)


# --------------------------------------------------------------------------
# Jobs
# --------------------------------------------------------------------------


def _case_id_for_series(session, series: Series) -> str | None:
    from backend.database.models import Study

    study = session.get(Study, series.study_id)
    return study.case_id if study else None


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: str, session: DbSession) -> ProcessingJob:
    job = session.get(ProcessingJob, job_id)
    if job is None:
        raise HTTPException(404, "job not found")
    return job


@router.get("/jobs", response_model=list[JobOut])
def list_jobs(
    session: DbSession,
    case_id: str | None = None,
    series_id: str | None = None,
    limit: int = 100,
) -> list[ProcessingJob]:
    stmt = select(ProcessingJob).order_by(ProcessingJob.created_at.desc()).limit(min(limit, 500))
    if case_id:
        stmt = stmt.where(ProcessingJob.case_id == case_id)
    if series_id:
        stmt = stmt.where(ProcessingJob.series_id == series_id)
    return list(session.execute(stmt).scalars())


@router.post("/jobs/{job_id}/cancel", response_model=JobOut)
def cancel_job(job_id: str, session: DbSession) -> ProcessingJob:
    job = session.get(ProcessingJob, job_id)
    if job is None:
        raise HTTPException(404, "job not found")
    try:
        sm.assert_transition(job.status, sm.STATE_CANCELLED)
    except sm.InvalidTransition as exc:
        raise HTTPException(409, str(exc)) from exc
    job.status = sm.STATE_CANCELLED
    from backend.database.models import utcnow

    job.finished_at = utcnow()
    session.commit()
    return job


@router.post("/jobs/{job_id}/retry", response_model=JobOut)
def retry_job(job_id: str, session: DbSession) -> ProcessingJob:
    """Re-queue a failed/cancelled job with its original config (idempotent)."""
    job = session.get(ProcessingJob, job_id)
    if job is None:
        raise HTTPException(404, "job not found")
    try:
        sm.assert_transition(job.status, sm.STATE_QUEUED)
    except sm.InvalidTransition as exc:
        raise HTTPException(409, str(exc)) from exc
    job.status = sm.STATE_QUEUED
    job.progress = 0
    job.error_code = None
    job.error_summary = None
    job.started_at = None
    job.finished_at = None
    session.commit()
    return job


@router.get("/jobs/{job_id}/validation", response_model=list[ValidationOut])
def job_validation(job_id: str, session: DbSession) -> list[ValidationRun]:
    job = session.get(ProcessingJob, job_id)
    if job is None:
        raise HTTPException(404, "job not found")
    return list(
        session.execute(select(ValidationRun).where(ValidationRun.job_id == job_id)).scalars()
    )


# --------------------------------------------------------------------------
# Segmentation
# --------------------------------------------------------------------------


@router.post(
    "/series/{series_id}/segmentations",
    response_model=JobCreated,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_segmentation(
    series_id: str, payload: SegmentRequest, session: DbSession
) -> JobCreated:
    series = session.get(Series, series_id)
    if series is None:
        raise HTTPException(404, "series not found")
    if not series.volume_path:
        raise HTTPException(409, "reconstruct the volume before segmenting")
    config: dict = {"method": payload.method, "organ": payload.organ}
    if payload.model_path:
        config["model_path"] = payload.model_path
    if payload.model_id:
        config["model_id"] = payload.model_id
    if payload.class_index is not None:
        config["class_index"] = int(payload.class_index)
    if payload.window_hu:
        config["window_hu"] = list(payload.window_hu)
    job = ProcessingJob(
        series_id=series_id,
        case_id=_case_id_for_series(session, series),
        job_type="segment",
        pipeline_version=PIPELINE_VERSION,
        model_version=payload.method,
        status=sm.STATE_QUEUED,
        config=config,
    )
    session.add(job)
    session.commit()
    return JobCreated(job_id=job.job_id, status=job.status)


@router.get("/series/{series_id}/segmentations", response_model=list[SegmentationOut])
def list_segmentations(series_id: str, session: DbSession) -> list[Segmentation]:
    return list(
        session.execute(
            select(Segmentation)
            .where(Segmentation.series_id == series_id)
            .order_by(Segmentation.created_at)
        ).scalars()
    )


@router.get("/segmentations/{segmentation_id}", response_model=SegmentationOut)
def get_segmentation(segmentation_id: str, session: DbSession) -> Segmentation:
    seg = session.get(Segmentation, segmentation_id)
    if seg is None:
        raise HTTPException(404, "segmentation not found")
    return seg


@router.get("/segmentations/{segmentation_id}/measurements", response_model=list[MeasurementOut])
def segmentation_measurements(segmentation_id: str, session: DbSession) -> list[Measurement]:
    return list(
        session.execute(
            select(Measurement).where(Measurement.segmentation_id == segmentation_id)
        ).scalars()
    )


@router.patch("/segmentations/{segmentation_id}", response_model=JobCreated)
def edit_segmentation(
    segmentation_id: str, payload: EditRequest, session: DbSession
) -> JobCreated:
    """Save manual corrections as a new revision (original prediction kept)."""
    seg = session.get(Segmentation, segmentation_id)
    if seg is None:
        raise HTTPException(404, "segmentation not found")
    if payload.segmentation_id != segmentation_id:
        raise HTTPException(422, "segmentation_id in body must match the URL")
    job = ProcessingJob(
        series_id=seg.series_id,
        case_id=seg.job.case_id if seg.job else None,
        job_type="edit",
        pipeline_version=PIPELINE_VERSION,
        status=sm.STATE_QUEUED,
        config={
            "segmentation_id": segmentation_id,
            "strokes": [s.model_dump() for s in payload.strokes],
        },
    )
    session.add(job)
    session.commit()
    return JobCreated(job_id=job.job_id, status=job.status)


@router.get("/segmentations/{segmentation_id}/mask-slice")
def mask_slice(
    segmentation_id: str,
    session: DbSession,
    axis: Literal["axial", "coronal", "sagittal"] = "axial",
    index: int = 0,
) -> Response:
    """One mask slice as raw uint8 bytes for the editor."""
    seg = session.get(Segmentation, segmentation_id)
    if seg is None:
        raise HTTPException(404, "segmentation not found")
    try:
        mask = mask_io.load_mask(seg.mask_path)
    except Exception as exc:
        raise HTTPException(409, f"mask unavailable: {exc}") from exc
    axis_map = {"axial": 0, "coronal": 1, "sagittal": 2}
    a = axis_map[axis]
    if not (0 <= index < mask.shape[a]):
        raise HTTPException(422, f"index {index} out of range for {axis} (0..{mask.shape[a]-1})")
    sl = [slice(None)] * 3
    sl[a] = index
    plane = mask[tuple(sl)].astype("uint8")
    return Response(content=plane.tobytes(), media_type="application/octet-stream")


# --------------------------------------------------------------------------
# Mesh
# --------------------------------------------------------------------------


@router.post(
    "/segmentations/{segmentation_id}/mesh",
    response_model=JobCreated,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_mesh(segmentation_id: str, payload: MeshRequest, session: DbSession) -> JobCreated:
    seg = session.get(Segmentation, segmentation_id)
    if seg is None:
        raise HTTPException(404, "segmentation not found")
    if payload.segmentation_id != segmentation_id:
        raise HTTPException(422, "segmentation_id in body must match the URL")
    job = ProcessingJob(
        series_id=seg.series_id,
        case_id=seg.job.case_id if seg.job else None,
        job_type="mesh",
        pipeline_version=PIPELINE_VERSION,
        status=sm.STATE_QUEUED,
        config={
            "segmentation_id": segmentation_id,
            "formats": payload.formats,
            "smoothing_iterations": payload.smoothing_iterations,
            "decimation": payload.decimation,
            "surface_closing_mm": payload.surface_closing_mm,
            "surface_smoothing_mm": payload.surface_smoothing_mm,
        },
    )
    session.add(job)
    session.commit()
    return JobCreated(job_id=job.job_id, status=job.status)


@router.get("/segmentations/{segmentation_id}/meshes", response_model=list[MeshOut])
def list_meshes(segmentation_id: str, session: DbSession) -> list[Mesh]:
    return list(
        session.execute(select(Mesh).where(Mesh.segmentation_id == segmentation_id)).scalars()
    )


# --------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------


@router.post(
    "/segmentations/{segmentation_id}/validate",
    response_model=JobCreated,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_validation(
    segmentation_id: str, payload: ValidateRequest, session: DbSession
) -> JobCreated:
    seg = session.get(Segmentation, segmentation_id)
    if seg is None:
        raise HTTPException(404, "segmentation not found")
    if payload.segmentation_id != segmentation_id:
        raise HTTPException(422, "segmentation_id in body must match the URL")
    if not Path(payload.reference_mask_path).exists():
        raise HTTPException(422, "reference_mask_path does not exist on the server")
    job = ProcessingJob(
        series_id=seg.series_id,
        case_id=seg.job.case_id if seg.job else None,
        job_type="validate",
        pipeline_version=PIPELINE_VERSION,
        status=sm.STATE_QUEUED,
        config={
            "segmentation_id": segmentation_id,
            "reference_mask_path": payload.reference_mask_path,
            "reference_id": payload.reference_id,
        },
    )
    session.add(job)
    session.commit()
    return JobCreated(job_id=job.job_id, status=job.status)


# --------------------------------------------------------------------------
# Artifacts
# --------------------------------------------------------------------------


@router.get("/artifacts", response_model=list[ArtifactOut])
def list_artifacts(
    session: DbSession,
    case_id: str | None = None,
    job_id: str | None = None,
    kind: str | None = None,
    limit: int = 200,
) -> list[Artifact]:
    stmt = select(Artifact).order_by(Artifact.created_at.desc()).limit(min(limit, 1000))
    if case_id:
        stmt = stmt.where(Artifact.case_id == case_id)
    if job_id:
        stmt = stmt.where(Artifact.job_id == job_id)
    if kind:
        stmt = stmt.where(Artifact.kind == kind)
    return list(session.execute(stmt).scalars())


@router.get("/artifacts/{artifact_id}")
def download_artifact(artifact_id: str, session: DbSession) -> FileResponse:
    art = session.get(Artifact, artifact_id)
    if art is None:
        raise HTTPException(404, "artifact not found")
    path = Path(art.file_path)
    # Never trust stored paths blindly; require containment in the storage root.
    from backend.storage import is_within

    root = get_settings().storage_root
    if not path.exists() or not is_within(root, path):
        raise HTTPException(410, "artifact file missing or outside the storage root")
    return FileResponse(path, media_type=art.content_type, filename=path.name)


# --------------------------------------------------------------------------
# Models / settings
# --------------------------------------------------------------------------


@router.get("/models", response_model=list[ModelInfoOut])
def list_models() -> list[ModelInfoOut]:
    models_dir = Path(__file__).resolve().parents[3] / "models"
    return [ModelInfoOut(**m.__dict__) for m in discover_models(models_dir)]


@router.get("/system/info")
def system_info() -> dict:
    from backend.evaluation.report import runtime_environment

    return {
        "pipeline_version": PIPELINE_VERSION,
        "runtime": runtime_environment(),
        "storage_root": str(get_settings().storage_root),
    }
