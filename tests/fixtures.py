"""Synthetic DICOM series generator (validation plan section 3).

Builds de-identified CT series with known geometry so every GEO fixture can be
created programmatically: shuffled filenames, reversed order, conflicting
InstanceNumber, oblique planes, gaps, duplicates, mixed orientation and
missing metadata.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pydicom
from pydicom.dataset import Dataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, CTImageStorage, generate_uid

STUDY_UID = generate_uid()
FRAME_OF_REF_UID = generate_uid()


@dataclass
class SeriesSpec:
    """Description of a synthetic axial/oblique CT stack."""

    n_slices: int = 16
    rows: int = 64
    columns: int = 64
    spacing_mm: tuple[float, float] = (1.0, 1.0)  # (row, column)
    slice_gap_mm: float = 1.0  # centre-to-centre interval along the normal
    origin_xyz: tuple[float, float, float] = (-32.0, -32.0, 0.0)
    # Direction cosines: row axis then column axis (axial => axial normal +z).
    row_cosines: tuple[float, float, float] = (1.0, 0.0, 0.0)
    column_cosines: tuple[float, float, float] = (0.0, 1.0, 0.0)
    reverse_acquisition: bool = False
    shuffle_files: bool = False
    instance_number_offset: int = 0
    conflicting_instance_numbers: bool = False
    gap_after_slice: int | None = None  # insert an extra-large gap after this index
    gap_size_mm: float = 6.0
    duplicate_last: bool = False
    omit_position_last: bool = False
    omit_orientation_last: bool = False
    omit_pixel_spacing_last: bool = False
    slice_thickness_mm: float | None = None
    spacing_between_slices_mm: float | None = None
    mixed_orientation_from: int | None = None
    rescale_slope: float = 1.0
    rescale_intercept: float = -1024.0
    modality: str = "CT"
    sphere_center_kji: tuple[float, float, float] | None = None
    sphere_radius_vox: float = 10.0
    sphere_value_hu: float = 45.0
    background_hu: float = -1000.0
    localizer_last: bool = False


def _sphere_mask(spec: SeriesSpec) -> np.ndarray:
    """(k, j, i) volume with a bright sphere for segmentation tests."""
    k = np.arange(spec.rows)[:, None, None]  # placeholder broadcast helper
    kk = np.arange(spec.n_slices)[:, None, None]
    jj = np.arange(spec.rows)[None, :, None]
    ii = np.arange(spec.columns)[None, None, :]
    center = spec.sphere_center_kji or (
        spec.n_slices / 2.0,
        spec.rows / 2.0,
        spec.columns / 2.0,
    )
    dist = np.sqrt(
        (kk - center[0]) ** 2 + (jj - center[1]) ** 2 + (ii - center[2]) ** 2
    )
    mask = dist <= spec.sphere_radius_vox
    del k
    return mask


def _make_slice(spec: SeriesSpec, index: int, position: tuple[float, float, float],
                orientation: tuple[float, ...], pixel_array: np.ndarray) -> Dataset:
    meta = FileMetaDataset()
    meta.MediaStorageSOPClassUID = CTImageStorage
    meta.MediaStorageSOPInstanceUID = generate_uid()
    meta.TransferSyntaxUID = ExplicitVRLittleEndian

    ds = Dataset()
    ds.file_meta = meta
    ds.SOPClassUID = CTImageStorage
    ds.SOPInstanceUID = meta.MediaStorageSOPInstanceUID
    ds.PatientName = "Synthetic^Phantom"  # only present inside files; never stored
    ds.PatientID = "ANON-SYNTH"
    ds.Modality = spec.modality
    ds.StudyInstanceUID = STUDY_UID
    ds.SeriesInstanceUID = _series_uid(spec)
    ds.FrameOfReferenceUID = FRAME_OF_REF_UID
    ds.StudyDate = "20260101"
    ds.StudyDescription = "Synthetic geometry fixture"
    ds.SeriesDescription = "anato3d fixture"
    ds.InstanceNumber = (
        (spec.n_slices - index if spec.conflicting_instance_numbers else index + 1)
        + spec.instance_number_offset
    )
    ds.ImagePositionPatient = [float(v) for v in position]
    ds.ImageOrientationPatient = [float(v) for v in orientation]
    ds.PixelSpacing = [float(spec.spacing_mm[0]), float(spec.spacing_mm[1])]
    if spec.slice_thickness_mm is not None:
        ds.SliceThickness = float(spec.slice_thickness_mm)
    if spec.spacing_between_slices_mm is not None:
        ds.SpacingBetweenSlices = float(spec.spacing_between_slices_mm)
    ds.Rows = spec.rows
    ds.Columns = spec.columns
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated = 16
    ds.BitsStored = 16
    ds.HighBit = 15
    ds.PixelRepresentation = 1
    ds.RescaleSlope = spec.rescale_slope
    ds.RescaleIntercept = spec.rescale_intercept
    ds.ImageType = ["ORIGINAL", "PRIMARY", "AXIAL"]
    ds.PixelData = pixel_array.astype(np.int16).tobytes()
    return ds


_SERIES_UIDS: dict[int, str] = {}


def _series_uid(spec: SeriesSpec) -> str:
    key = id(spec)
    if key not in _SERIES_UIDS:
        _SERIES_UIDS[key] = generate_uid()
    return _SERIES_UIDS[key]


def _pixel_data(spec: SeriesSpec, slice_index: int) -> np.ndarray:
    """Stored (pre-rescale) values; stored = (HU - intercept) / slope."""
    stored_background = (spec.background_hu - spec.rescale_intercept) / spec.rescale_slope
    arr = np.full((spec.rows, spec.columns), stored_background, dtype=np.float64)
    if spec.sphere_center_kji is not None:
        vol = _sphere_mask(spec)
        arr[vol[slice_index]] = (
            spec.sphere_value_hu - spec.rescale_intercept
        ) / spec.rescale_slope
    # Mild deterministic texture so files differ.
    rng = np.random.default_rng(1000 + slice_index)
    arr += rng.normal(0, 2.0, size=arr.shape)
    return np.clip(arr, -32768, 32767)


def write_series(dest: Path, spec: SeriesSpec | None = None) -> list[Path]:
    """Write one synthetic series to disk; returns file paths in write order."""
    spec = spec or SeriesSpec()
    dest.mkdir(parents=True, exist_ok=True)
    orientation = list(spec.row_cosines) + list(spec.column_cosines)
    entries: list[tuple[int, tuple[float, float, float], tuple[float, ...], np.ndarray]] = []

    # Slices advance along the plane normal so oblique stacks stay consistent.
    normal = np.cross(
        np.asarray(spec.row_cosines, dtype=float),
        np.asarray(spec.column_cosines, dtype=float),
    )
    normal = normal / np.linalg.norm(normal)

    for i in range(spec.n_slices):
        pos_tuple = (
            spec.origin_xyz[0] + i * spec.slice_gap_mm * float(normal[0]),
            spec.origin_xyz[1] + i * spec.slice_gap_mm * float(normal[1]),
            spec.origin_xyz[2] + i * spec.slice_gap_mm * float(normal[2]),
        )
        pos = pos_tuple
        if spec.gap_after_slice is not None and i > spec.gap_after_slice:
            extra = spec.gap_size_mm - spec.slice_gap_mm
            pos = (pos[0], pos[1], pos[2] + extra)
        ori = orientation
        if spec.mixed_orientation_from is not None and i >= spec.mixed_orientation_from:
            # Rotate the row cosines 15 degrees about z: incompatible plane.
            theta = math.radians(15.0)
            ori = (
                math.cos(theta), math.sin(theta), 0.0,
                -math.sin(theta), math.cos(theta), 0.0,
            )
        entries.append((i, pos, tuple(ori), _pixel_data(spec, i)))

    if spec.reverse_acquisition:
        entries = entries[::-1]
    if spec.shuffle_files:
        rng = np.random.default_rng(42)
        order = rng.permutation(len(entries))
        entries = [entries[o] for o in order]
    if spec.localizer_last:
        i, pos, ori, arr = entries[-1]
        ds = _make_slice(spec, i, pos, ori, arr)
        ds.ImageType = ["ORIGINAL", "PRIMARY", "LOCALIZER"]
        path = dest / f"{i:04d}_localizer.dcm"
        ds.save_as(str(path), enforce_file_format=True)
        entries = entries[:-1]

    paths: list[Path] = []
    for i, pos, ori, arr in entries:
        eff_pos = pos
        eff_ori = ori
        if spec.omit_position_last and i == spec.n_slices - 1:
            eff_pos = None
        if spec.omit_orientation_last and i == spec.n_slices - 1:
            eff_ori = None
        ds = _make_slice(spec, i, pos, ori, arr)
        if eff_pos is None:
            del ds.ImagePositionPatient
        if eff_ori is None:
            del ds.ImageOrientationPatient
        if spec.omit_pixel_spacing_last and i == spec.n_slices - 1:
            del ds.PixelSpacing
        path = dest / f"{i:04d}_{ds.SOPInstanceUID[:8]}.dcm"
        ds.save_as(str(path), enforce_file_format=True)
        paths.append(path)

    if spec.duplicate_last and paths:
        src = paths[-1]
        dup = dest / f"{src.stem}_dup.dcm"
        dup.write_bytes(src.read_bytes())
        paths.append(dup)
    return paths


def write_mixed_geometry_series(dest: Path) -> list[Path]:
    """Two compatible-looking files with different dimensions (GEO-009)."""
    dest.mkdir(parents=True, exist_ok=True)
    spec_a = SeriesSpec(n_slices=4, rows=32, columns=32)
    spec_b = SeriesSpec(n_slices=4, rows=64, columns=64)
    # Force both specs to share study/series UIDs by writing via spec_a copy.
    paths: list[Path] = []
    for spec, tag in ((spec_a, "a"), (spec_b, "b")):
        for i in range(spec.n_slices):
            pos = (spec.origin_xyz[0], spec.origin_xyz[1], i * spec.slice_gap_mm)
            ds = _make_slice(spec, i, pos, (1.0, 0.0, 0.0, 0.0, 1.0, 0.0), _pixel_data(spec, i))
            # Share the series UID so grouping sees one series.
            ds.StudyInstanceUID = STUDY_UID
            ds.SeriesInstanceUID = _series_uid(spec_a)
            path = dest / f"{tag}{i:04d}.dcm"
            ds.save_as(str(path), enforce_file_format=True)
            paths.append(path)
    return paths


def sphere_reference_mask(spec: SeriesSpec) -> np.ndarray:
    """Ground-truth mask matching the synthetic sphere (segmentation tests)."""
    return _sphere_mask(spec).astype(np.uint8)
