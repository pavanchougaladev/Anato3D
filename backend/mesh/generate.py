"""Surface mesh generation from segmentation masks (TRD section 7).

Vertices are produced in voxel coordinates by marching cubes and then mapped
to physical LPS millimetres through the recorded volume geometry, so exports
carry correct scaling and orientation.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np
from scipy import ndimage, sparse
from skimage import measure

logger = logging.getLogger(__name__)


class MeshError(Exception):
    pass


@dataclass
class Mesh:
    """Triangle mesh with explicit physical units (millimetres, LPS)."""

    vertices: np.ndarray  # (V, 3) float64, physical mm
    faces: np.ndarray  # (F, 3) int64 vertex indices
    settings: dict = field(default_factory=dict)


def mask_to_mesh(
    mask: np.ndarray,
    geometry: dict,
    *,
    iso_level: float = 0.5,
    step_size: int = 1,
    smoothing_iterations: int = 0,
    smoothing_lambda: float = 0.5,
    surface_closing_mm: float = 5.0,
    surface_smoothing_mm: float = 2.4,
) -> Mesh:
    """Extract a smooth anatomical surface from a label mask.

    `geometry` must carry origin/spacing/direction in mm (LPS). Everything here
    works on copies only; the source mask is never modified.

    Two stages stand between the voxel mask and the exported surface, both
    expressed in millimetres so they behave the same whatever the voxel size:

    * `surface_closing_mm` closes gaps narrower than that radius (morphological
      closing). A threshold mask of a head is a hollow shell — scalp and brain
      are bright, skull is dark — so marching cubes renders two nested surfaces
      with a trench between them instead of a head. Closing bridges those thin
      gaps and leaves wide openings (sinuses, foramen) alone.
    * `surface_smoothing_mm` is the Gaussian sigma applied to the signed
      distance field *before* extraction. A binary volume only knows "in" and
      "out", so marching cubes drops every vertex on a voxel-face midpoint and
      the surface keeps the voxel staircase (worst along the coarsest axis,
      usually the slice direction). Blurring the distance field puts the zero
      level set through the interpolated boundary, which removes the staircase
      without the volume loss that post-hoc vertex smoothing causes.

    `smoothing_iterations` then runs Taubin (λ|μ) smoothing on the extracted
    vertices, which polishes the remaining facets at almost constant volume.

    Structures thinner than the closing radius / smoothing sigma are absorbed
    by construction; pass 0 for either parameter to keep them.
    """
    data = np.asarray(mask)
    if data.ndim != 3:
        raise MeshError("mask must be a 3D array in (k, j, i) order")
    if not np.any(data > 0):
        raise MeshError("mask is empty — nothing to extract (mesh gate: empty surface)")
    if step_size < 1:
        raise MeshError("step_size must be >= 1")

    spacing_xyz = tuple(float(v) for v in geometry["spacing_xyz_mm"])
    spacing_kji = (spacing_xyz[2], spacing_xyz[1], spacing_xyz[0])
    data_min = float(data.min())
    data_max = float(data.max())
    padded_voxels = 0
    if data_min == data_max:
        # A mask that fills the whole volume with one value has no boundary
        # inside the array. Pad a one-voxel zero background so the volume
        # boundary becomes an extractable surface instead of failing (this
        # happens e.g. when a segmentation floods the entire field of view).
        logger.warning(
            "mask is uniform (min==max==%s); padding one voxel of background "
            "so the volume boundary can be extracted",
            data_min,
        )
        data = np.pad(data, 1, mode="constant", constant_values=0)
        padded_voxels = 1
        data_min = float(data.min())
        data_max = float(data.max())
    # Keep iso_level strictly inside the data range: at the extremes marching
    # cubes produces an empty surface (or rejects the level outright).
    if not (data_min < iso_level < data_max):
        adjusted = 0.5 * (data_min + data_max)
        logger.warning(
            "iso_level %s outside open data range (%s, %s); using %s",
            iso_level, data_min, data_max, adjusted,
        )
        iso_level = adjusted
    binary = data >= iso_level
    closing_mm = max(0.0, float(surface_closing_mm))
    smoothing_mm = max(0.0, float(surface_smoothing_mm))
    if padded_voxels:
        # The mask has no interior boundary at all, so the surface is the edge of
        # the field of view: closing and blurring would only round off a box that
        # is not anatomy to begin with.
        closing_mm = 0.0
        smoothing_mm = 0.0
    mask_voxels = int(binary.sum())
    if closing_mm > 0:
        binary = _close_gaps(binary, spacing_kji, closing_mm)
    closed_voxels = int(binary.sum())
    if smoothing_mm > 0:
        field = _smoothed_signed_distance(binary, spacing_kji, smoothing_mm)
        level = 0.0
    else:
        field = binary.astype(np.float32)
        level = 0.5
    try:
        verts_vox, faces, _normals, _values = measure.marching_cubes(
            field,
            level=level,
            spacing=spacing_kji,
            step_size=step_size,
            allow_degenerate=False,
        )
    except (ValueError, RuntimeError) as exc:
        raise MeshError(f"marching cubes failed: {exc}") from exc

    # verts_vox columns are (k, j, i) in millimetres relative to the first voxel.
    # Map back to voxel indices, then to (i, j, k) and apply direction/origin:
    # world = origin + direction @ diag(spacing_xyz) @ (i, j, k)
    kji = verts_vox[:, [0, 1, 2]]
    origin = np.asarray(geometry["origin_xyz_mm"], dtype=float)
    direction = np.asarray(geometry["direction_matrix"], dtype=float)
    spacing_xyz = np.asarray(spacing_xyz, dtype=float)  # geometry stores (x, y, z)
    if padded_voxels:
        # Indices grew by one voxel per axis; shift the origin back so the
        # resulting vertices stay in the source mask's world space.
        origin = origin - direction @ spacing_xyz
    spacing_kji_arr = spacing_xyz[::-1]  # (z, y, x) to match (k, j, i) columns
    idx_kji = kji / spacing_kji_arr  # back to voxel indices
    ijk = idx_kji[:, ::-1]  # (i, j, k)
    world = origin[:, None] + (direction @ (spacing_xyz[:, None] * ijk.T))

    mesh = Mesh(
        vertices=np.ascontiguousarray(world.T),
        faces=np.ascontiguousarray(faces, dtype=np.int64),
        settings={
            "iso_level": float(iso_level),
            "step_size": int(step_size),
            "smoothing_iterations": int(smoothing_iterations),
            "smoothing_lambda": float(smoothing_lambda),
            "surface_closing_mm": closing_mm,
            "surface_smoothing_mm": smoothing_mm,
            "surface_field": "signed_distance_gaussian" if smoothing_mm > 0 else "binary",
            "surface_mask_voxels": closed_voxels,
            "surface_closing_added_pct": (
                round(100.0 * (closed_voxels - mask_voxels) / mask_voxels, 2) if mask_voxels else 0.0
            ),
            "method": "marching_cubes (skimage)",
            "coordinate_convention": geometry.get("coordinate_convention", "DICOM LPS"),
            "units": "mm",
            "padding_voxels": int(padded_voxels),
        },
    )
    if smoothing_iterations > 0:
        mesh = taubin_smooth(mesh, iterations=smoothing_iterations, lambd=smoothing_lambda)
    return mesh


def _close_gaps(
    inside: np.ndarray, spacing_kji: tuple[float, float, float], radius_mm: float
) -> np.ndarray:
    """Morphological closing by a ball of `radius_mm` (dilate, then erode).

    Distances come from Euclidean distance transforms sampled in millimetres,
    so the structuring element is a true ball in physical space even when the
    voxels are highly anisotropic. The volume is zero-padded first so a mask
    that reaches the edge of the field of view is still closed correctly, then
    cropped back to its original extent.
    """
    pad = int(np.ceil(radius_mm / min(spacing_kji))) + 2
    padded = np.pad(inside, pad, mode="constant", constant_values=False)
    d_out = ndimage.distance_transform_edt(~padded, sampling=spacing_kji)
    dilated = padded | (d_out <= radius_mm)
    d_in = ndimage.distance_transform_edt(dilated, sampling=spacing_kji)
    closed = d_in > radius_mm
    crop = (slice(pad, -pad),) * 3
    return closed[crop]


def _smoothed_signed_distance(
    inside: np.ndarray,
    spacing_kji: tuple[float, float, float],
    sigma_mm: float,
) -> np.ndarray:
    """Signed distance field of the mask, Gaussian-blurred (positive inside).

    Distances are computed in millimetres and the sigma is converted to voxels
    per axis (`sigma_mm / spacing_axis`), so the blur is isotropic in physical
    space: a 3 mm slice axis is blurred over three times fewer voxels than a
    1 mm in-plane axis but over the same distance.
    """
    d_inside = ndimage.distance_transform_edt(inside, sampling=spacing_kji)
    d_outside = ndimage.distance_transform_edt(~inside, sampling=spacing_kji)
    field = (d_inside - d_outside).astype(np.float32)
    if sigma_mm <= 0:
        return field
    sigma = tuple(float(sigma_mm) / s for s in spacing_kji)
    smooth = ndimage.gaussian_filter(field, sigma=sigma, mode="nearest")
    # Blurring a distance field by sigma moves the zero level set inward wherever
    # the surface is convex: phi_smooth = phi + (sigma^2 / 2) * laplacian(phi).
    # Single-pass first-order correction (smooth - 0.5 * sigma^2 * laplacian(smooth))
    # underestimates the curvature on anisotropic grids and smaller anatomy,
    # leading to significant volume shrinkage (up to 15-20% loss).
    # Performing iterative deblurring (3 iterations) converges the boundary level-set
    # back to the true physical boundary while keeping high-frequency noise suppressed.
    corrected = smooth.copy()
    coeff = 0.5 * float(sigma_mm) ** 2
    for _ in range(3):
        lapl = _laplacian_mm(corrected, spacing_kji)
        corrected = smooth - coeff * lapl
    return corrected


def _laplacian_mm(
    field: np.ndarray, spacing_kji: tuple[float, float, float]
) -> np.ndarray:
    """Numerical Laplacian in physical units (1/mm^2), per-axis spacing aware."""
    total = np.zeros_like(field)
    for axis, spacing in enumerate(spacing_kji):
        if field.shape[axis] < 3:
            continue
        first = np.gradient(field, axis=axis)
        second = np.gradient(first, axis=axis)
        total += second / (spacing * spacing)
    return total


def _neighbor_average(faces: np.ndarray, n_vertices: int) -> sparse.csr_matrix:
    """Row-normalised adjacency: `W @ verts` gives each vertex's neighbour mean."""
    if n_vertices == 0 or faces.size == 0:
        return sparse.csr_matrix((n_vertices, n_vertices))
    edges = np.vstack([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
    edges = np.vstack([edges, edges[:, ::-1]])
    adjacency = sparse.coo_matrix(
        (np.ones(edges.shape[0], dtype=np.float64), (edges[:, 0], edges[:, 1])),
        shape=(n_vertices, n_vertices),
    ).tocsr()
    adjacency.data = np.ones_like(adjacency.data)  # duplicate edges count once
    degree = np.asarray(adjacency.sum(axis=1)).ravel()
    degree[degree == 0] = 1.0
    return sparse.diags(1.0 / degree) @ adjacency


def laplacian_smooth(mesh: Mesh, *, iterations: int = 1, lambd: float = 0.5) -> Mesh:
    """Uniform Laplacian smoothing on a copy; original mesh stays intact."""
    verts = mesh.vertices.astype(np.float64).copy()
    weights = _neighbor_average(mesh.faces, verts.shape[0])
    for _ in range(iterations):
        verts += lambd * (weights @ verts - verts)
    return Mesh(vertices=verts, faces=mesh.faces.copy(), settings=dict(mesh.settings))


def taubin_smooth(
    mesh: Mesh, *, iterations: int = 10, lambd: float = 0.5, mu: float = -0.53
) -> Mesh:
    """Taubin (λ|μ) smoothing: removes facets with almost no volume loss.

    Plain Laplacian smoothing shrinks a surface every pass; alternating a
    positive and a negative step acts as a low-pass filter with near-unit gain
    at low frequencies, so the anatomy keeps its size while the voxel facets go.
    """
    if iterations <= 0 or mesh.vertices.shape[0] == 0:
        return Mesh(vertices=mesh.vertices.copy(), faces=mesh.faces.copy(), settings=dict(mesh.settings))
    verts = mesh.vertices.astype(np.float64).copy()
    weights = _neighbor_average(mesh.faces, verts.shape[0])
    for _ in range(iterations):
        verts += lambd * (weights @ verts - verts)
        verts += mu * (weights @ verts - verts)
    settings = dict(mesh.settings)
    settings.update({"mesh_smoothing": "taubin", "taubin_lambda": float(lambd), "taubin_mu": float(mu)})
    return Mesh(vertices=verts, faces=mesh.faces.copy(), settings=settings)


def decimate_mesh(mesh: Mesh, target_reduction: float = 0.5) -> Mesh:
    """Simple vertex-cluster decimation for viewer level-of-detail.

    Prototype-grade quadric-free clustering; traceable via settings so the
    exported full-resolution mesh is never replaced by this result.
    """
    if not 0.0 <= target_reduction < 1.0:
        raise MeshError("target_reduction must be in [0, 1)")
    if target_reduction == 0.0 or mesh.vertices.shape[0] == 0:
        return Mesh(vertices=mesh.vertices.copy(), faces=mesh.faces.copy(), settings=dict(mesh.settings))

    bounds_min = mesh.vertices.min(axis=0)
    extent = np.maximum(mesh.vertices.max(axis=0) - bounds_min, 1e-9)
    target_vertices = max(1, int(round(mesh.vertices.shape[0] * (1.0 - target_reduction))))
    # Triangle meshes are surfaces, so the number of occupied grid cells grows
    # with resolution^2 rather than resolution^3. Start from that estimate and
    # refine against the real cluster count so the requested reduction is
    # honoured instead of massively overshooting it.
    n_cells = max(1, min(int(round(np.sqrt(target_vertices / 2.0))), 1 << 20))
    inverse = np.zeros(mesh.vertices.shape[0], dtype=np.int64)
    n_unique = 0
    for _ in range(5):
        cell = extent / n_cells
        cell_index = np.floor((mesh.vertices - bounds_min) / cell).astype(np.int64)
        np.clip(cell_index, 0, (1 << 21) - 1, out=cell_index)
        # Pack the 3-D cell index into one integer key: a 1-D sort is far
        # cheaper than np.unique(axis=0) on hundreds of thousands of rows.
        packed = (cell_index[:, 0] << 42) | (cell_index[:, 1] << 21) | cell_index[:, 2]
        unique_keys, inverse = np.unique(packed, return_inverse=True)
        inverse = inverse.reshape(-1)
        n_unique = int(unique_keys.shape[0])
        if n_unique <= target_vertices:
            break
        n_cells = max(1, int(round(n_cells * np.sqrt(target_vertices / n_unique))))
    counts = np.bincount(inverse, minlength=n_unique)
    new_verts = np.stack(
        [
            np.bincount(inverse, weights=mesh.vertices[:, axis], minlength=n_unique)
            for axis in range(3)
        ],
        axis=1,
    ) / counts[:, None]

    new_faces_raw = inverse[mesh.faces]
    degenerate = (
        (new_faces_raw[:, 0] == new_faces_raw[:, 1])
        | (new_faces_raw[:, 1] == new_faces_raw[:, 2])
        | (new_faces_raw[:, 0] == new_faces_raw[:, 2])
    )
    new_faces = np.unique(new_faces_raw[~degenerate], axis=0)
    settings = dict(mesh.settings)
    settings.update(
        {
            "decimated": True,
            "decimation_target_reduction": float(target_reduction),
            "decimation_method": "vertex clustering",
        }
    )
    return Mesh(vertices=new_verts, faces=new_faces.astype(np.int64), settings=settings)
