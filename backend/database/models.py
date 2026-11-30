"""SQLAlchemy models for the Anato3D data model.

Mirrors the PostgreSQL starter schema in 05_Backend_Database_Schema.docx while
remaining portable to SQLite for the single-user local prototype. UUIDs are
stored as 36-char strings so both backends behave identically.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    BigInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def new_uuid() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Case(Base):
    __tablename__ = "cases"

    case_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    anonymization_status: Mapped[str] = mapped_column(Text, nullable=False, default="unknown")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    studies: Mapped[list["Study"]] = relationship(back_populates="case", cascade="all, delete-orphan")
    audit_events: Mapped[list["AuditEvent"]] = relationship(
        back_populates="case", cascade="all, delete-orphan"
    )


class Study(Base):
    __tablename__ = "studies"

    study_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    case_id: Mapped[str] = mapped_column(
        ForeignKey("cases.case_id", ondelete="CASCADE"), nullable=False, index=True
    )
    study_uid_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    study_date: Mapped[datetime | None] = mapped_column(Date, nullable=True)
    study_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    case: Mapped[Case] = relationship(back_populates="studies")
    series: Mapped[list["Series"]] = relationship(back_populates="study", cascade="all, delete-orphan")


class Series(Base):
    __tablename__ = "series"

    series_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    study_id: Mapped[str] = mapped_column(
        ForeignKey("studies.study_id", ondelete="CASCADE"), nullable=False, index=True
    )
    import_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    series_uid_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    modality: Mapped[str] = mapped_column(Text, nullable=False)
    series_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    rows_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    columns_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    slice_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    geometry_status: Mapped[str] = mapped_column(Text, nullable=False, default="pending")
    geometry_report: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    volume_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    study: Mapped[Study] = relationship(back_populates="series")
    instances: Mapped[list["DicomInstance"]] = relationship(
        back_populates="series", cascade="all, delete-orphan"
    )
    jobs: Mapped[list["ProcessingJob"]] = relationship(back_populates="series")


class DicomInstance(Base):
    __tablename__ = "dicom_instances"
    __table_args__ = (UniqueConstraint("series_id", "file_hash", name="uq_series_file_hash"),)

    instance_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    series_id: Mapped[str] = mapped_column(
        ForeignKey("series.series_id", ondelete="CASCADE"), nullable=False, index=True
    )
    sop_uid_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    file_hash: Mapped[str] = mapped_column(Text, nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    position_xyz: Mapped[list | None] = mapped_column(JSON, nullable=True)
    orientation: Mapped[list | None] = mapped_column(JSON, nullable=True)
    pixel_spacing: Mapped[list | None] = mapped_column(JSON, nullable=True)
    instance_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    instance_status: Mapped[str] = mapped_column(Text, nullable=False, default="parsed")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    series: Mapped[Series] = relationship(back_populates="instances")


class ProcessingJob(Base):
    __tablename__ = "processing_jobs"

    job_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    # Nullable: import jobs run before any series exists.
    series_id: Mapped[str | None] = mapped_column(
        ForeignKey("series.series_id", ondelete="CASCADE"), nullable=True, index=True
    )
    case_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    job_type: Mapped[str] = mapped_column(Text, nullable=False)
    pipeline_version: Mapped[str] = mapped_column(Text, nullable=False)
    model_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="queued")
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    config: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    series: Mapped[Series] = relationship(back_populates="jobs")
    segmentations: Mapped[list["Segmentation"]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )
    validation_runs: Mapped[list["ValidationRun"]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )


class Segmentation(Base):
    __tablename__ = "segmentations"
    __table_args__ = (
        UniqueConstraint("job_id", "label_name", "revision", name="uq_job_label_revision"),
    )

    segmentation_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    job_id: Mapped[str] = mapped_column(
        ForeignKey("processing_jobs.job_id", ondelete="CASCADE"), nullable=False, index=True
    )
    series_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    label_name: Mapped[str] = mapped_column(Text, nullable=False)
    method: Mapped[str] = mapped_column(Text, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    mask_path: Mapped[str] = mapped_column(Text, nullable=False)
    source_segmentation_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    volume_mm3: Mapped[float | None] = mapped_column(Float, nullable=True)
    surface_area_mm2: Mapped[float | None] = mapped_column(Float, nullable=True)
    geometry_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    job: Mapped[ProcessingJob] = relationship(back_populates="segmentations")
    meshes: Mapped[list["Mesh"]] = relationship(back_populates="segmentation", cascade="all, delete-orphan")
    measurements: Mapped[list["Measurement"]] = relationship(
        back_populates="segmentation", cascade="all, delete-orphan"
    )


class Mesh(Base):
    __tablename__ = "meshes"

    mesh_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    segmentation_id: Mapped[str] = mapped_column(
        ForeignKey("segmentations.segmentation_id", ondelete="CASCADE"), nullable=False, index=True
    )
    format: Mapped[str] = mapped_column(Text, nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    viewer_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    vertex_count: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    face_count: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    watertight: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    mesh_volume_mm3: Mapped[float | None] = mapped_column(Float, nullable=True)
    qa_report: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    settings: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    segmentation: Mapped[Segmentation] = relationship(back_populates="meshes")


class Measurement(Base):
    __tablename__ = "measurements"

    measurement_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    segmentation_id: Mapped[str] = mapped_column(
        ForeignKey("segmentations.segmentation_id", ondelete="CASCADE"), nullable=False, index=True
    )
    measurement_name: Mapped[str] = mapped_column(Text, nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[str] = mapped_column(Text, nullable=False)
    method: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    segmentation: Mapped[Segmentation] = relationship(back_populates="measurements")


class ValidationRun(Base):
    __tablename__ = "validation_runs"

    validation_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    job_id: Mapped[str] = mapped_column(
        ForeignKey("processing_jobs.job_id", ondelete="CASCADE"), nullable=False, index=True
    )
    reference_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    dice_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    iou_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    hd95_mm: Mapped[float | None] = mapped_column(Float, nullable=True)
    average_surface_distance_mm: Mapped[float | None] = mapped_column(Float, nullable=True)
    volume_error_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    runtime_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    report_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    metrics_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    job: Mapped[ProcessingJob] = relationship(back_populates="validation_runs")


class AuditEvent(Base):
    __tablename__ = "audit_events"

    event_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    case_id: Mapped[str | None] = mapped_column(
        ForeignKey("cases.case_id", ondelete="SET NULL"), nullable=True, index=True
    )
    actor_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    details: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    case: Mapped[Case | None] = relationship(back_populates="audit_events")


class ImportRecord(Base):
    """Tracks one uploaded archive/folder import for a case."""

    __tablename__ = "imports"

    import_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    case_id: Mapped[str] = mapped_column(
        ForeignKey("cases.case_id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_name: Mapped[str] = mapped_column(Text, nullable=False)
    source_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="queued")
    file_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    parse_errors: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Artifact(Base):
    """Downloadable outputs; every artifact links back to its producing job."""

    __tablename__ = "artifacts"

    artifact_id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    case_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    job_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    label: Mapped[str] = mapped_column(Text, nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    content_type: Mapped[str] = mapped_column(Text, nullable=False, default="application/octet-stream")
    byte_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
