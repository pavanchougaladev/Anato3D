"""Minimal NRRD read/write for segmentation masks.

NRRD keeps masks in a documented, widely readable format without pulling in
heavy IO dependencies. Geometry (origin/spacing/direction) travels in the
NRRD space fields plus the JSON sidecar written next to the mask.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

NRRD_DTYPE_MAP = {
    np.dtype(np.uint8): "unsigned char",
    np.dtype(np.uint16): "unsigned short",
    np.dtype(np.int16): "short",
    np.dtype(np.float32): "float",
    np.dtype(np.float64): "double",
}


class MaskIOError(Exception):
    pass


def write_nrrd(
    data: np.ndarray,
    path: Path,
    *,
    spacing_kji: tuple[float, float, float] | None = None,
    origin_xyz: tuple[float, float, float] | None = None,
    direction_matrix: list[list[float]] | None = None,
    space: str = "3D-right-handed",
) -> Path:
    """Write a 3D array as an uncompressed NRRD file.

    NRRD `spacings` follow axis order (k, j, i) to match the array layout.
    """
    arr = np.asarray(data)
    if arr.ndim != 3:
        raise MaskIOError("only 3D arrays are supported")
    dtype = NRRD_DTYPE_MAP.get(arr.dtype)
    if dtype is None:
        arr = arr.astype(np.uint8)
        dtype = "unsigned char"
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    header_lines = [
        "NRRD0004",
        f"type: {dtype}",
        f"dimension: {arr.ndim}",
        f"sizes: {arr.shape[0]} {arr.shape[1]} {arr.shape[2]}",
        "encoding: raw",
        f"endian: {'big' if arr.dtype.byteorder == '>' else 'little'}",
        f"space: {space}",
    ]
    if spacing_kji is not None:
        header_lines.append(
            f"spacings: {float(spacing_kji[0])} {float(spacing_kji[1])} {float(spacing_kji[2])}"
        )
    if origin_xyz is not None:
        header_lines.append(
            f"space origin: ({float(origin_xyz[0])},{float(origin_xyz[1])},{float(origin_xyz[2])})"
        )
    if direction_matrix is not None:
        flat = [float(v) for row in direction_matrix for v in row]
        header_lines.append("space directions: " + " ".join(f"({v})" for v in flat))
    header_lines.append("")
    header = ("\n".join(header_lines) + "\n").encode("ascii")
    with open(path, "wb") as fh:
        fh.write(header)
        fh.write(np.ascontiguousarray(arr).tobytes())
    return path


def read_nrrd(path: Path) -> np.ndarray:
    """Read a raw-encoded NRRD file written by `write_nrrd` (or compatible)."""
    path = Path(path)
    with open(path, "rb") as fh:
        raw = fh.read()
    marker = b"\n\n"
    split_at = raw.find(marker)
    if split_at < 0:
        raise MaskIOError("malformed NRRD: header/data separator not found")
    header_text = raw[: split_at + 1].decode("ascii", "replace")
    body = raw[split_at + 2 :]

    fields: dict[str, str] = {}
    for line in header_text.splitlines():
        if not line or line.startswith("NRRD") or line.startswith("#"):
            continue
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()

    if fields.get("encoding", "raw") != "raw":
        raise MaskIOError(f"unsupported NRRD encoding: {fields.get('encoding')}")
    dtype_name = fields.get("type", "unsigned char")
    dtype_lookup = {v: k for k, v in NRRD_DTYPE_MAP.items()}
    dtype = dtype_lookup.get(dtype_name)
    if dtype is None:
        raise MaskIOError(f"unsupported NRRD type: {dtype_name}")
    sizes = [int(v) for v in fields.get("sizes", "").split()]
    if len(sizes) != 3:
        raise MaskIOError("only 3D NRRD files are supported")
    expected = int(np.prod(sizes)) * np.dtype(dtype).itemsize
    if len(body) < expected:
        raise MaskIOError("NRRD data section shorter than header declares")
    arr = np.frombuffer(body[:expected], dtype=dtype).reshape(sizes)
    return arr.copy()


def write_mask_with_sidecar(
    mask: np.ndarray,
    out_dir,
    *,
    geometry: dict,
    metadata: dict,
) -> dict:
    """Write mask.nrrd + metadata.json sidecar; returns paths.

    Sidecar follows the artifact directory convention (doc 05 section 5).
    """
    from backend.storage import write_json

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    spacing = geometry.get("spacing_xyz_mm", [1.0, 1.0, 1.0])
    origin = geometry.get("origin_xyz_mm", [0.0, 0.0, 0.0])
    direction = geometry.get("direction_matrix")
    mask_path = write_nrrd(
        mask,
        out / "mask.nrrd",
        # geometry spacing is (x, y, z); NRRD spacings follow array (k, j, i).
        spacing_kji=(spacing[2], spacing[1], spacing[0]),
        origin_xyz=(origin[0], origin[1], origin[2]),
        direction_matrix=direction,
    )
    voxels = int(np.count_nonzero(mask))
    voxel_volume = float(spacing[0] * spacing[1] * spacing[2])
    sidecar = {
        **metadata,
        "geometry": geometry,
        "mask_file": mask_path.name,
        "voxel_count": voxels,
        "volume_mm3": voxels * voxel_volume,
        "units": {"volume": "mm^3", "length": "mm"},
    }
    write_json(out / "metadata.json", sidecar)
    return {"mask_path": mask_path, "sidecar_path": out / "metadata.json"}


def load_mask(out_dir) -> np.ndarray:
    return read_nrrd(Path(out_dir) / "mask.nrrd")
