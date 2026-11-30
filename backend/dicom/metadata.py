"""Defensive DICOM metadata parsing (TRD section 3).

Only patient-independent geometry and acquisition metadata is extracted.
Original UID strings are kept server-side only as one-way hashes for the
database (doc 05 section 1); raw patient identifiers are never stored.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pydicom

from backend.dicom.geometry import GeometryError, PlaneAxes


class DicomParseError(Exception):
    """A file could not be interpreted as a supported DICOM instance."""


@dataclass
class ParsedInstance:
    """Normalized per-file metadata used by grouping, QA and reconstruction."""

    path: Path
    sop_uid_hash: str
    study_uid_hash: str
    series_uid_hash: str
    frame_of_reference_hash: str | None
    modality: str
    rows: int
    columns: int
    pixel_spacing: tuple[float, float] | None
    position: tuple[float, float, float] | None
    orientation: tuple[float, float, float, float, float, float] | None
    slice_thickness: float | None
    spacing_between_slices: float | None
    rescale_slope: float
    rescale_intercept: float
    instance_number: int | None
    image_type: list[str]
    number_of_frames: int
    bits_stored: int | None
    samples_per_pixel: int | None

    @property
    def is_multi_frame(self) -> bool:
        return self.number_of_frames > 1

    @property
    def is_localizer(self) -> bool:
        return any("LOCALIZER" in str(v).upper() for v in self.image_type)


def hash_uid(uid: str | None) -> str | None:
    """One-way hash of a DICOM UID for correlation without exposing it."""
    if not uid:
        return None
    return hashlib.sha256(str(uid).encode("utf-8")).hexdigest()


def _as_float_tuple(ds: object, keyword: str, expected: int) -> tuple[float, ...] | None:
    raw = getattr(ds, keyword, None)
    if raw is None:
        return None
    try:
        values = tuple(float(v) for v in raw)
    except (TypeError, ValueError) as exc:
        raise DicomParseError(f"{keyword} contains non-numeric values") from exc
    if len(values) != expected:
        raise DicomParseError(f"{keyword} must contain {expected} values, got {len(values)}")
    return values


def parse_instance(path: Path) -> ParsedInstance:
    """Parse one DICOM file defensively; raise DicomParseError when unusable."""
    try:
        ds = pydicom.dcmread(str(path), stop_before_pixels=True, force=True)
    except Exception as exc:  # pydicom raises many exception types
        raise DicomParseError(f"unreadable DICOM file: {exc}") from exc

    modality = str(getattr(ds, "Modality", "") or "")
    if not modality:
        raise DicomParseError("missing Modality (0008,0060)")

    sop_uid = str(getattr(ds, "SOPInstanceUID", "") or "")
    if not sop_uid:
        raise DicomParseError("missing SOPInstanceUID (0008,0018)")
    study_uid = str(getattr(ds, "StudyInstanceUID", "") or "")
    series_uid = str(getattr(ds, "SeriesInstanceUID", "") or "")
    if not study_uid or not series_uid:
        raise DicomParseError("missing Study/Series Instance UID")

    rows = int(getattr(ds, "Rows", 0) or 0)
    columns = int(getattr(ds, "Columns", 0) or 0)
    if rows <= 0 or columns <= 0:
        raise DicomParseError("missing or invalid Rows/Columns (0028,0010/0011)")

    pixel_spacing = _as_float_tuple(ds, "PixelSpacing", 2)
    position = _as_float_tuple(ds, "ImagePositionPatient", 3)
    orientation = _as_float_tuple(ds, "ImageOrientationPatient", 6)
    if orientation is not None:
        try:
            PlaneAxes.from_iop(orientation)
        except GeometryError as exc:
            raise DicomParseError(f"invalid ImageOrientationPatient: {exc}") from exc

    def _opt_float(keyword: str) -> float | None:
        raw = getattr(ds, keyword, None)
        if raw is None:
            return None
        try:
            return float(raw)
        except (TypeError, ValueError) as exc:
            raise DicomParseError(f"{keyword} is not numeric") from exc

    slope = _opt_float("RescaleSlope")
    intercept = _opt_float("RescaleIntercept")
    if slope is None:
        slope = 1.0
    if intercept is None:
        intercept = 0.0

    image_type_raw = getattr(ds, "ImageType", []) or []
    image_type = [str(v).upper() for v in image_type_raw]

    number_of_frames = 1
    raw_frames = getattr(ds, "NumberOfFrames", None)
    if raw_frames is not None:
        try:
            number_of_frames = max(1, int(raw_frames))
        except (TypeError, ValueError):
            number_of_frames = 1

    instance_number: int | None = None
    try:
        raw_in = getattr(ds, "InstanceNumber", None)
        if raw_in is not None:
            instance_number = int(raw_in)
    except (TypeError, ValueError):
        instance_number = None

    for_ = getattr(ds, "FrameOfReferenceUID", None)
    bits_stored = getattr(ds, "BitsStored", None)
    spp = getattr(ds, "SamplesPerPixel", None)

    return ParsedInstance(
        path=Path(path),
        sop_uid_hash=hash_uid(sop_uid),
        study_uid_hash=hash_uid(study_uid),
        series_uid_hash=hash_uid(series_uid),
        frame_of_reference_hash=hash_uid(str(for_) if for_ else None),
        modality=modality,
        rows=rows,
        columns=columns,
        pixel_spacing=(pixel_spacing[0], pixel_spacing[1]) if pixel_spacing else None,
        position=(position[0], position[1], position[2]) if position else None,
        orientation=(orientation[0], orientation[1], orientation[2], orientation[3], orientation[4], orientation[5])
        if orientation
        else None,
        slice_thickness=_opt_float("SliceThickness"),
        spacing_between_slices=_opt_float("SpacingBetweenSlices"),
        rescale_slope=float(slope),
        rescale_intercept=float(intercept),
        instance_number=instance_number,
        image_type=image_type,
        number_of_frames=number_of_frames,
        bits_stored=int(bits_stored) if bits_stored is not None else None,
        samples_per_pixel=int(spp) if spp is not None else None,
    )


def read_pixels(path: ParsedInstance, enforce_modality_scaling: bool = True) -> np.ndarray:
    """Read pixel data and apply RescaleSlope/Intercept when required (GEO-011)."""
    ds = pydicom.dcmread(str(path.path), force=True)
    arr = ds.pixel_array.astype(np.float32)
    if enforce_modality_scaling and (path.rescale_slope != 1.0 or path.rescale_intercept != 0.0):
        arr = arr * np.float32(path.rescale_slope) + np.float32(path.rescale_intercept)
    return arr


def metadata_summary(inst: ParsedInstance) -> dict:
    """Patient-independent metadata report (FR-02), missing fields noted."""
    missing: list[str] = []
    if inst.position is None:
        missing.append("ImagePositionPatient")
    if inst.orientation is None:
        missing.append("ImageOrientationPatient")
    if inst.pixel_spacing is None:
        missing.append("PixelSpacing")
    if inst.slice_thickness is None:
        missing.append("SliceThickness")
    if inst.spacing_between_slices is None:
        missing.append("SpacingBetweenSlices")
    return {
        "modality": inst.modality,
        "rows": inst.rows,
        "columns": inst.columns,
        "pixel_spacing_mm": list(inst.pixel_spacing) if inst.pixel_spacing else None,
        "slice_thickness_mm": inst.slice_thickness,
        "spacing_between_slices_mm": inst.spacing_between_slices,
        "rescale_slope": inst.rescale_slope,
        "rescale_intercept": inst.rescale_intercept,
        "instance_number": inst.instance_number,
        "image_type": inst.image_type,
        "number_of_frames": inst.number_of_frames,
        "is_localizer": inst.is_localizer,
        "bits_stored": inst.bits_stored,
        "samples_per_pixel": inst.samples_per_pixel,
        "missing_fields": missing,
        "sop_uid_hash": inst.sop_uid_hash,
    }
