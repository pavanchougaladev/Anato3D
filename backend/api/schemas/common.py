"""Shared Pydantic schemas for the Anato3D API (TRD section 8)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class CaseCreate(BaseModel):
    display_name: str = Field(min_length=1, max_length=200)
    anonymization_status: str = Field(default="assumed_deidentified")


class CaseOut(ORMModel):
    case_id: str
    display_name: str
    anonymization_status: str
    created_at: datetime
    updated_at: datetime


class ImportOut(ORMModel):
    import_id: str
    case_id: str
    source_name: str
    status: str
    file_count: int
    error_count: int
    parse_errors: list[Any] = []
    created_at: datetime
    finished_at: datetime | None = None


class QACheckOut(BaseModel):
    check_id: str
    severity: str
    title: str
    condition: str
    impact: str
    next_action: str
    details: dict[str, Any] = Field(default_factory=dict)


class GeometryQAOut(BaseModel):
    status: str
    checks: list[QACheckOut]
    slice_positions_mm: list[float]
    spacing_mm: float | None
    slice_count: int
    orientation_deg: dict[str, Any] | None = None


class SeriesOut(ORMModel):
    series_id: str
    study_id: str
    import_id: str | None
    modality: str
    series_description: str | None
    rows_count: int | None
    columns_count: int | None
    slice_count: int | None
    geometry_status: str
    created_at: datetime


class SeriesDetailOut(SeriesOut):
    geometry_report: dict[str, Any]
    volume_path: str | None


class ReconstructRequest(BaseModel):
    allow_warnings: bool = False
    override_reason: str | None = Field(default=None, max_length=1000)


class SegmentRequest(BaseModel):
    method: Literal["baseline", "ai"] = "baseline"
    organ: str = Field(default="spleen", max_length=64)
    model_path: str | None = None
    # Foundation model id (vista3d | nv-segment-ct | monai-physio); used when
    # method == "ai" and no explicit TorchScript model_path is given.
    model_id: str | None = Field(default=None, max_length=64)
    # Multi-structure output selection: pick one class, or omit for all foreground.
    class_index: int | None = Field(default=None, ge=0)
    window_hu: tuple[float, float] | None = None


class StrokeSchema(BaseModel):
    axis: Literal["axial", "coronal", "sagittal"] = "axial"
    index: int
    points: list[tuple[float, float]]
    radius_mm: float = Field(default=3.0, gt=0, le=100)
    spacing_uv_mm: tuple[float, float] = (1.0, 1.0)
    value: Literal[0, 1] = 1


class EditRequest(BaseModel):
    segmentation_id: str
    strokes: list[StrokeSchema] = Field(min_length=1)


class MeshRequest(BaseModel):
    segmentation_id: str
    formats: list[Literal["stl", "obj"]] = Field(default_factory=lambda: ["stl"])
    smoothing_iterations: int = Field(default=20, ge=0, le=50)
    decimation: float = Field(default=0.0, ge=0.0, le=0.95)
    # Surface reconstruction controls, in millimetres so they mean the same thing
    # whatever the voxel size: close gaps thinner than this radius (a threshold
    # head mask is a hollow shell), then blur the signed distance field by this
    # sigma before extracting the isosurface.
    surface_closing_mm: float = Field(default=5.0, ge=0.0, le=20.0)
    surface_smoothing_mm: float = Field(default=2.4, ge=0.0, le=10.0)


class ValidateRequest(BaseModel):
    segmentation_id: str
    reference_mask_path: str
    reference_id: str | None = None


class SegmentationOut(ORMModel):
    segmentation_id: str
    job_id: str
    series_id: str | None
    label_name: str
    method: str
    revision: int
    mask_path: str
    source_segmentation_id: str | None
    volume_mm3: float | None
    surface_area_mm2: float | None
    created_at: datetime


class MeshOut(ORMModel):
    mesh_id: str
    segmentation_id: str
    format: str
    file_path: str
    viewer_path: str | None
    vertex_count: int | None
    face_count: int | None
    watertight: bool | None
    mesh_volume_mm3: float | None
    qa_report: dict[str, Any]
    settings: dict[str, Any]
    created_at: datetime


class MeasurementOut(ORMModel):
    measurement_id: str
    segmentation_id: str
    measurement_name: str
    value: float
    unit: str
    method: str


class JobOut(ORMModel):
    job_id: str
    series_id: str | None
    case_id: str | None
    job_type: str
    pipeline_version: str
    model_version: str | None
    status: str
    progress: int
    config: dict[str, Any]
    error_code: str | None
    error_summary: str | None
    result: dict[str, Any] | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class JobCreated(BaseModel):
    job_id: str
    status: str


class ValidationOut(ORMModel):
    validation_id: str
    job_id: str
    reference_id: str | None
    dice_score: float | None
    iou_score: float | None
    hd95_mm: float | None
    average_surface_distance_mm: float | None
    volume_error_pct: float | None
    runtime_seconds: float | None
    report_path: str | None
    metrics_json: dict[str, Any]
    created_at: datetime


class ArtifactOut(ORMModel):
    artifact_id: str
    case_id: str | None
    job_id: str | None
    kind: str
    label: str
    content_type: str
    byte_size: int | None
    created_at: datetime


class ErrorOut(BaseModel):
    detail: str
    error_code: str | None = None


class ModelInfoOut(BaseModel):
    name: str
    version: str
    available: bool
    target_organ: str | None
    modality: str | None
    preprocessing: dict[str, Any]
    notes: str


class VolumeGeometryOut(BaseModel):
    shape_ksji: list[int]
    geometry: dict[str, Any]
    modality: str
    value_units: str
    slice_count: int


class AuditEventOut(ORMModel):
    event_id: str
    case_id: str | None
    action: str
    timestamp: datetime
    details: dict[str, Any]
