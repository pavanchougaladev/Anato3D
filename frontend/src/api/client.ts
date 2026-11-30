/** Typed frontend API client for the Anato3D FastAPI backend.

All calls target `/api/v1/...`; the Vite dev server proxies `/api` to the
backend (see vite.config.ts), so URLs stay relative. If the backend was
started with ANATO3D_API_KEY, call `setApiKey()` once at startup.
*/

const BASE = "/api/v1";

let apiKey: string | null = null;

/** Configure the optional X-API-Key guard (backend setting ANATO3D_API_KEY). */
export function setApiKey(key: string | null): void {
  apiKey = key;
}

/* ---------------------------------------------------------------- types -- */

export interface Case {
  case_id: string;
  display_name: string;
  anonymization_status: string;
  created_at: string;
  updated_at: string;
}

export interface Job {
  job_id: string;
  series_id: string | null;
  case_id: string | null;
  job_type: string;
  pipeline_version: string;
  model_version: string | null;
  status: string;
  progress: number;
  config: Record<string, unknown>;
  error_code: string | null;
  error_summary: string | null;
  result: Record<string, unknown> | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface JobCreated {
  job_id: string;
  status: string;
}

export interface QACheck {
  check_id: string;
  severity: string; // blocking | warning | info
  title: string;
  condition: string;
  impact: string;
  next_action: string;
  details?: Record<string, unknown>;
}

export interface GeometryQA {
  status: string; // pass | warning | blocked | pending
  checks: QACheck[];
  slice_positions_mm: number[];
  spacing_mm?: number | null;
  slice_count: number;
  orientation_deg?: Record<string, unknown> | null;
}

export interface Series {
  series_id: string;
  study_id: string;
  import_id: string | null;
  modality: string;
  series_description: string | null;
  rows_count: number | null;
  columns_count: number | null;
  slice_count: number | null;
  geometry_status: string;
  created_at: string;
  geometry_report: Record<string, unknown>;
  volume_path: string | null;
}

export interface ImportInfo {
  import_id: string;
  case_id: string;
  source_name: string;
  status: string;
  file_count: number;
  error_count: number;
  parse_errors: unknown[];
  created_at: string;
  finished_at: string | null;
}

export interface VolumeGeometry {
  shape_ksji: number[];
  geometry: Record<string, unknown>;
  modality: string;
  value_units: string;
  slice_count: number;
}

export interface Segmentation {
  segmentation_id: string;
  job_id: string;
  series_id: string | null;
  label_name: string;
  method: string;
  revision: number;
  mask_path: string;
  source_segmentation_id: string | null;
  volume_mm3: number | null;
  surface_area_mm2: number | null;
  created_at: string;
}

export interface Stroke {
  axis: "axial" | "coronal" | "sagittal";
  index: number;
  points: [number, number][];
  radius_mm: number;
  spacing_uv_mm: [number, number];
  value: 0 | 1;
}

export interface Mesh {
  mesh_id: string;
  segmentation_id: string;
  format: string;
  file_path: string;
  viewer_path: string | null;
  vertex_count: number | null;
  face_count: number | null;
  watertight: boolean | null;
  mesh_volume_mm3: number | null;
  qa_report: Record<string, unknown>;
  settings: Record<string, unknown>;
  created_at: string;
}

export interface MeshPreview {
  vertices_mm: number[][];
  faces: number[][];
  centroid_mm: number[];
  vertex_count: number;
  face_count: number;
  decimated: boolean;
  units: string;
  coordinate_convention: string;
}

export interface Measurement {
  measurement_id: string;
  segmentation_id: string;
  measurement_name: string;
  value: number;
  unit: string;
  method: string;
}

export interface ValidationRun {
  validation_id: string;
  job_id: string;
  reference_id: string | null;
  dice_score: number | null;
  iou_score: number | null;
  hd95_mm: number | null;
  average_surface_distance_mm: number | null;
  volume_error_pct: number | null;
  runtime_seconds: number | null;
  report_path: string | null;
  metrics_json: Record<string, unknown>;
  created_at: string;
}

export interface Artifact {
  artifact_id: string;
  case_id: string | null;
  job_id: string | null;
  kind: string;
  label: string;
  content_type: string;
  byte_size: number | null;
  created_at: string;
}

export interface SeriesPresets {
  modality: string;
  presets: { name: string; window_center: number; window_width: number }[];
  auto_window: { window_center: number; window_width: number };
  value_units: string;
  shape_ksji: number[];
}

export type Axis = "axial" | "coronal" | "sagittal";

/** Registered segmentation model (baseline TorchScript or foundation bundle). */
export interface ModelInfo {
  name: string;
  version: string;
  available: boolean;
  target_organ: string | null;
  modality: string | null;
  preprocessing: Record<string, unknown>;
  notes: string;
}

/* -------------------------------------------------------------- helpers -- */

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  if (apiKey) headers.set("X-API-Key", apiKey);
  const res = await fetch(`${BASE}${path}`, { ...init, headers });
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  if (!res.ok) throw new Error(text || `HTTP ${res.status}`);
  return (text ? JSON.parse(text) : undefined) as T;
}

async function requestBlob(path: string, init?: RequestInit): Promise<Blob> {
  const headers = new Headers(init?.headers);
  if (apiKey) headers.set("X-API-Key", apiKey);
  const res = await fetch(`${BASE}${path}`, { ...init, headers });
  if (!res.ok) throw new Error(await res.text().catch(() => `HTTP ${res.status}`));
  return res.blob();
}

function qs(params: Record<string, string | number | undefined | null>): string {
  const search = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") search.set(k, String(v));
  }
  const s = search.toString();
  return s ? `?${s}` : "";
}

/** Poll a job until it leaves queued/running (state machine terminal states). */
export async function waitForJob(
  jobId: string,
  onProgress?: (job: Job) => void,
  intervalMs = 1000
): Promise<Job> {
  for (;;) {
    const job = await api.getJob(jobId);
    if (onProgress) onProgress(job);
    if (job.status !== "queued" && job.status !== "running") return job;
    await new Promise((r) => setTimeout(r, intervalMs));
  }
}

/** Trigger a browser download of a fetched blob. */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

/* ------------------------------------------------------------------ api -- */

export const api = {
  /* cases */
  listCases: () => request<Case[]>("/cases"),
  caseDetails: (caseId: string) => request<Case>(`/cases/${caseId}`),
  createCase: (displayName: string) =>
    request<Case>("/cases", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ display_name: displayName }),
    }),
  deleteCase: (caseId: string) => request<void>(`/cases/${caseId}`, { method: "DELETE" }),
  caseAudit: (caseId: string) =>
    request<{ event_id: string; action: string; timestamp: string; details: Record<string, unknown> }[]>(
      `/cases/${caseId}/audit`
    ),

  /* imports & series */
  uploadImport: async (caseId: string, file: File): Promise<JobCreated> => {
    const form = new FormData();
    form.append("file", file, file.name);
    return request<JobCreated>(`/cases/${caseId}/imports`, { method: "POST", body: form });
  },
  getImport: (importId: string) => request<ImportInfo>(`/imports/${importId}`),
  importSeries: (importId: string) => request<Series[]>(`/imports/${importId}/series`),
  caseSeries: (caseId: string) => request<Series[]>(`/cases/${caseId}/series`),
  getSeries: (seriesId: string) => request<Series>(`/series/${seriesId}`),
  seriesQuality: (seriesId: string) =>
    request<GeometryQA>(`/series/${seriesId}/quality`).then((r) => ({
      status: r.status,
      checks: r.checks ?? [],
      slice_positions_mm: r.slice_positions_mm ?? [],
      spacing_mm: r.spacing_mm ?? null,
      slice_count: r.slice_count ?? 0,
      orientation_deg: r.orientation_deg ?? null,
    })),
  rerunQuality: (seriesId: string) => request<GeometryQA>(`/series/${seriesId}/quality`, { method: "POST" }),
  seriesVolume: (seriesId: string) => request<VolumeGeometry>(`/series/${seriesId}/volume`),
  reconstruct: (seriesId: string, opts?: { allow_warnings?: boolean; override_reason?: string }) =>
    request<JobCreated>(`/series/${seriesId}/reconstruct`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        allow_warnings: opts?.allow_warnings ?? false,
        override_reason: opts?.override_reason ?? null,
      }),
    }),

  /* jobs */
  getJob: (jobId: string) => request<Job>(`/jobs/${jobId}`),
  listJobs: (filter?: { case_id?: string; series_id?: string; limit?: number }) =>
    request<Job[]>(`/jobs${qs(filter ?? {})}`),
  cancelJob: (jobId: string) => request<Job>(`/jobs/${jobId}/cancel`, { method: "POST" }),
  retryJob: (jobId: string) => request<Job>(`/jobs/${jobId}/retry`, { method: "POST" }),

  /* segmentation */
  segment: (
    seriesId: string,
    opts?: {
      method?: "baseline" | "ai";
      organ?: string;
      model_path?: string | null;
      // Foundation model id (vista3d | nv-segment-ct | monai-physio).
      model_id?: string | null;
      // Multi-structure output selection; omit for all foreground classes.
      class_index?: number | null;
      window_hu?: [number, number] | null;
    }
  ) =>
    request<JobCreated>(`/series/${seriesId}/segmentations`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        method: opts?.method ?? "baseline",
        organ: opts?.organ ?? "spleen",
        model_path: opts?.model_path ?? null,
        model_id: opts?.model_id ?? null,
        class_index: opts?.class_index ?? null,
        window_hu: opts?.window_hu ?? null,
      }),
    }),
  listSegmentations: (seriesId: string) => request<Segmentation[]>(`/series/${seriesId}/segmentations`),
  getSegmentation: (segmentationId: string) => request<Segmentation>(`/segmentations/${segmentationId}`),
  editSegmentation: (segmentationId: string, strokes: Stroke[]) =>
    request<JobCreated>(`/segmentations/${segmentationId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ segmentation_id: segmentationId, strokes }),
    }),
  measurements: (segmentationId: string) =>
    request<Measurement[]>(`/segmentations/${segmentationId}/measurements`),

  /* mesh */
  createMesh: (
    segmentationId: string,
    opts?: {
      formats?: ("stl" | "obj")[];
      smoothing_iterations?: number;
      decimation?: number;
      surface_closing_mm?: number;
      surface_smoothing_mm?: number;
    }
  ) =>
    request<JobCreated>(`/segmentations/${segmentationId}/mesh`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        segmentation_id: segmentationId,
        formats: opts?.formats ?? ["stl", "obj"],
        smoothing_iterations: opts?.smoothing_iterations ?? 20,
        decimation: opts?.decimation ?? 0,
        surface_closing_mm: opts?.surface_closing_mm ?? 5.0,
        surface_smoothing_mm: opts?.surface_smoothing_mm ?? 2.4,
      }),
    }),
  listMeshes: (segmentationId: string) => request<Mesh[]>(`/segmentations/${segmentationId}/meshes`),
  meshPreview: (meshId: string, maxVertices = 60000) =>
    request<MeshPreview>(`/meshes/${meshId}/preview${qs({ max_vertices: maxVertices })}`),

  /* validation */
  validate: (segmentationId: string, referenceMaskPath: string, referenceId?: string) =>
    request<JobCreated>(`/segmentations/${segmentationId}/validate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        segmentation_id: segmentationId,
        reference_mask_path: referenceMaskPath,
        reference_id: referenceId ?? null,
      }),
    }),
  jobValidation: (jobId: string) => request<ValidationRun[]>(`/jobs/${jobId}/validation`),

  /* artifacts */
  listArtifacts: (filter?: { case_id?: string; job_id?: string; kind?: string }) =>
    request<Artifact[]>(`/artifacts${qs(filter ?? {})}`),
  downloadArtifact: (artifactId: string, filename: string) =>
    requestBlob(`/artifacts/${artifactId}`).then((blob) => saveBlob(blob, filename)),

  /* viewer data */
  seriesPresets: (seriesId: string) => request<SeriesPresets>(`/series/${seriesId}/presets`),
  sliceUrl: (
    seriesId: string,
    opts: { axis: Axis; index: number; window_center?: number; window_width?: number }
  ) =>
    `${BASE}/series/${seriesId}/slice${qs({
      axis: opts.axis,
      index: opts.index,
      window_center: opts.window_center,
      window_width: opts.window_width,
    })}`,
  overlayUrl: (segmentationId: string, opts: { axis: Axis; index: number }) =>
    `${BASE}/segmentations/${segmentationId}/overlay${qs(opts)}`,

  /* system */
  listModels: () => request<ModelInfo[]>("/models"),
  systemInfo: () =>
    request<{ pipeline_version: string; runtime: Record<string, unknown>; storage_root: string }>(
      "/system/info"
    ),
};
