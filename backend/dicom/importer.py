"""DICOM import: archive safety, defensive parsing and series grouping (TRD section 3).

Accepts a ZIP archive or a list of loose files. Path traversal, unsupported
entries and oversized payloads are rejected before any file is written.
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from backend.config import get_settings
from backend.dicom.metadata import DicomParseError, ParsedInstance, parse_instance
from backend.storage import is_within, safe_filename, sha256_file


class ArchiveSecurityError(Exception):
    """An uploaded archive is unsafe or exceeds configured limits."""


@dataclass
class ImportOutcome:
    """Result of scanning one import source."""

    instances: list[ParsedInstance] = field(default_factory=list)
    parse_errors: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    file_count: int = 0


def _validate_member_name(name: str) -> str:
    """Reject absolute paths, traversal and drive letters inside archives."""
    if not name or name.endswith("/"):
        raise ArchiveSecurityError(f"unsupported archive entry: {name!r}")
    posix = PurePosixPath(name.replace("\\", "/"))
    if posix.is_absolute() or name.startswith("/"):
        raise ArchiveSecurityError(f"absolute path in archive entry: {name!r}")
    if ".." in posix.parts:
        raise ArchiveSecurityError(f"path traversal in archive entry: {name!r}")
    if posix.drive or ":" in str(posix).split("/")[0]:
        raise ArchiveSecurityError(f"drive letter in archive entry: {name!r}")
    return str(posix)


def extract_archive(data: bytes, dest_dir: Path, source_name: str = "upload.zip") -> list[Path]:
    """Safely extract a ZIP upload into dest_dir; returns written file paths."""
    settings = get_settings()
    dest_dir.mkdir(parents=True, exist_ok=True)
    if len(data) > settings.max_upload_bytes:
        raise ArchiveSecurityError(
            f"upload exceeds the {settings.max_upload_bytes} byte limit"
        )
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ArchiveSecurityError(f"malformed ZIP archive: {exc}") from exc

    with zf:
        infos = zf.infolist()
        if len(infos) > settings.max_archive_files:
            raise ArchiveSecurityError(
                f"archive contains {len(infos)} entries; limit is {settings.max_archive_files}"
            )
        total_unpacked = 0
        written: list[Path] = []
        for info in infos:
            name = _validate_member_name(info.filename)
            # Reject symlink entries (Unix mode bits in external_attr).
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ArchiveSecurityError(f"symlink entry in archive: {name!r}")
            total_unpacked += info.file_size
            if total_unpacked > settings.max_unpacked_bytes:
                raise ArchiveSecurityError(
                    f"archive expands beyond the {settings.max_unpacked_bytes} byte limit"
                )
            if info.is_dir():
                continue
            target = dest_dir / safe_filename(Path(name).name)
            if not is_within(dest_dir, target):
                raise ArchiveSecurityError(f"entry escapes destination: {name!r}")
            with zf.open(info) as src, open(target, "wb") as out:
                out.write(src.read())
            written.append(target)
        return written


def _group_key(inst: ParsedInstance) -> tuple[str, str, str]:
    """Group by Study/Series Instance UID plus modality (all hashed)."""
    return (inst.study_uid_hash or "", inst.series_uid_hash or "", inst.modality)


def scan_files(paths: list[Path], dest_dir: Path | None = None) -> ImportOutcome:
    """Parse a list of DICOM files into instances, capturing per-file errors.

    Unsupported objects (multi-frame, localizers) are recorded in `skipped`
    and routed to an explicit unsupported state instead of the simple
    single-frame CT path (TRD section 3).
    """
    outcome = ImportOutcome()
    settings = get_settings()
    for path in paths:
        if path.is_dir():
            continue
        outcome.file_count += 1
        if outcome.file_count > settings.max_archive_files:
            outcome.parse_errors.append(
                {"file": path.name, "error": "file limit exceeded; remaining files skipped"}
            )
            break
        try:
            inst = parse_instance(path)
        except DicomParseError as exc:
            outcome.parse_errors.append({"file": path.name, "error": str(exc)})
            continue
        except Exception as exc:  # defensive: never abort the whole import
            outcome.parse_errors.append({"file": path.name, "error": f"unexpected: {exc}"})
            continue
        if inst.is_multi_frame:
            outcome.skipped.append(
                {"file": path.name, "reason": "multi-frame object unsupported in MVP path"}
            )
            continue
        if inst.is_localizer:
            outcome.skipped.append({"file": path.name, "reason": "localizer/scout image"})
            continue
        outcome.instances.append(inst)
    return outcome


def import_archive(data: bytes, dest_dir: Path, source_name: str = "upload.zip") -> ImportOutcome:
    """Extract an archive into dest_dir then scan its files."""
    files = extract_archive(data, dest_dir, source_name)
    return scan_files(files, dest_dir)


@dataclass
class SeriesGroup:
    """One compatible imaging series discovered during import."""

    study_uid_hash: str
    series_uid_hash: str
    modality: str
    instances: list[ParsedInstance] = field(default_factory=list)


def group_series(instances: list[ParsedInstance]) -> tuple[list[SeriesGroup], list[dict]]:
    """Group instances by Study/Series UID; split incompatible ones.

    Instances with incompatible dimensions/orientation/spacing/frame-of-
    reference are moved into their own groups rather than merged silently
    (GEO-009). Returns (groups, exclusions).
    """
    groups: dict[tuple, SeriesGroup] = {}
    exclusions: list[dict] = []
    for inst in instances:
        key = _group_key(inst)
        group = groups.get(key)
        if group is None:
            group = SeriesGroup(
                study_uid_hash=inst.study_uid_hash or "",
                series_uid_hash=inst.series_uid_hash or "",
                modality=inst.modality,
            )
            groups[key] = group
        ref = group.instances[0] if group.instances else None
        if ref is None:
            group.instances.append(inst)
            continue
        if (inst.rows, inst.columns) != (ref.rows, ref.columns):
            exclusions.append(
                {
                    "sop_uid_hash": inst.sop_uid_hash,
                    "reason": "incompatible dimensions",
                    "expected": [ref.rows, ref.columns],
                    "actual": [inst.rows, inst.columns],
                }
            )
            # Split into a separate sub-group keyed by dimensions.
            sub_key = key + (f"dims:{inst.rows}x{inst.columns}",)
            sub = groups.get(sub_key)
            if sub is None:
                sub = SeriesGroup(
                    study_uid_hash=inst.study_uid_hash or "",
                    series_uid_hash=inst.series_uid_hash or f"{inst.series_uid_hash}#dims",
                    modality=inst.modality,
                )
                groups[sub_key] = sub
            sub.instances.append(inst)
            continue
        from backend.dicom.geometry import orientations_compatible

        if not orientations_compatible(ref.orientation or [], inst.orientation or []):
            exclusions.append(
                {
                    "sop_uid_hash": inst.sop_uid_hash,
                    "reason": "mixed orientation vectors",
                }
            )
            sub_key = key + (f"orient:{inst.sop_uid_hash}",)
            sub = groups.get(sub_key)
            if sub is None:
                sub = SeriesGroup(
                    study_uid_hash=inst.study_uid_hash or "",
                    series_uid_hash=f"{inst.series_uid_hash}#orient",
                    modality=inst.modality,
                )
                groups[sub_key] = sub
            sub.instances.append(inst)
            continue
        if ref.pixel_spacing and inst.pixel_spacing and any(
            abs(a - b) > 1e-3 for a, b in zip(ref.pixel_spacing, inst.pixel_spacing)
        ):
            exclusions.append(
                {
                    "sop_uid_hash": inst.sop_uid_hash,
                    "reason": "inconsistent pixel spacing",
                    "expected": list(ref.pixel_spacing),
                    "actual": list(inst.pixel_spacing),
                }
            )
            sub_key = key + (f"pspace:{inst.sop_uid_hash}",)
            sub = groups.get(sub_key)
            if sub is None:
                sub = SeriesGroup(
                    study_uid_hash=inst.study_uid_hash or "",
                    series_uid_hash=f"{inst.series_uid_hash}#pspace",
                    modality=inst.modality,
                )
                groups[sub_key] = sub
            sub.instances.append(inst)
            continue
        if ref.frame_of_reference_hash != inst.frame_of_reference_hash:
            exclusions.append(
                {
                    "sop_uid_hash": inst.sop_uid_hash,
                    "reason": "different FrameOfReferenceUID",
                }
            )
            continue
        group.instances.append(inst)
    result = [g for g in groups.values() if g.instances]
    return result, exclusions


def copy_sources(instances: list[ParsedInstance], source_dir: Path) -> list[dict]:
    """Copy source files into the immutable per-import store with hashes."""
    records: list[dict] = []
    seen_hashes: set[str] = set()
    for inst in instances:
        file_hash = sha256_file(inst.path)
        if file_hash in seen_hashes:
            records.append({"sop_uid_hash": inst.sop_uid_hash, "duplicate_of_existing": True})
            continue
        seen_hashes.add(file_hash)
        target = source_dir / f"{file_hash[:16]}_{safe_filename(inst.path.name)}"
        target.write_bytes(inst.path.read_bytes())
        inst.path = target
        records.append(
            {
                "sop_uid_hash": inst.sop_uid_hash,
                "file_hash": file_hash,
                "file_path": str(target),
            }
        )
    return records
