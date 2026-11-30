import { useEffect, useMemo, useState } from "react";
import {
  api,
  waitForJob,
  type Job,
  type Mesh,
  type MeshPreview,
  type Segmentation,
  type Series,
} from "../api/client";
import { Badge } from "../components/Badge";
import MeshViewport from "../imaging-viewer/MeshViewport";

/** Mesh inspection: surface extraction from the active segmentation, mesh QA,
 *  interactive 3D view and unit-aware STL/OBJ export (flow section 7). */
export default function MeshInspection({ caseId }: { caseId: string }) {
  const [seriesList, setSeriesList] = useState<Series[]>([]);
  const [seriesId, setSeriesId] = useState<string | null>(null);
  const [segmentations, setSegmentations] = useState<Segmentation[]>([]);
  const [segmentationId, setSegmentationId] = useState<string | null>(null);
  const [meshes, setMeshes] = useState<Mesh[]>([]);
  const [meshId, setMeshId] = useState<string | null>(null);
  const [preview, setPreview] = useState<MeshPreview | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const [busy, setBusy] = useState(false);
  const [decimation, setDecimation] = useState(0);
  // Surface reconstruction controls (mirror the backend MeshRequest bounds).
  const [surfaceClosingMm, setSurfaceClosingMm] = useState(5);
  const [surfaceSmoothingMm, setSurfaceSmoothingMm] = useState(2.4);
  const [smoothingIterations, setSmoothingIterations] = useState(20);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);

  const activeSeg = useMemo(
    () => segmentations.find((s) => s.segmentation_id === segmentationId) ?? null,
    [segmentations, segmentationId]
  );
  const activeMesh = useMemo(
    () => meshes.find((m) => m.mesh_id === meshId) ?? null,
    [meshes, meshId]
  );

  useEffect(() => {
    if (!caseId) return;
    void api
      .caseSeries(caseId)
      .then((list) => {
        setSeriesList(list);
        if (list.length > 0) setSeriesId(list[0].series_id);
      })
      .catch((e) => setLoadError(e instanceof Error ? e.message : String(e)));
  }, [caseId]);

  useEffect(() => {
    if (!seriesId) return;
    setSegmentations([]);
    setSegmentationId(null);
    setMeshes([]);
    setMeshId(null);
    void api
      .listSegmentations(seriesId)
      .then((list) => {
        setSegmentations(list);
        if (list.length > 0) setSegmentationId(list[list.length - 1].segmentation_id);
      })
      .catch((e) => setLoadError(e instanceof Error ? e.message : String(e)));
  }, [seriesId]);

  useEffect(() => {
    if (!segmentationId) {
      setMeshes([]);
      setMeshId(null);
      return;
    }
    void api
      .listMeshes(segmentationId)
      .then((list) => {
        setMeshes(list);
        setMeshId(list.length > 0 ? list[list.length - 1].mesh_id : null);
      })
      .catch(() => setMeshes([]));
  }, [segmentationId]);

  useEffect(() => {
    if (!meshId) {
      setPreview(null);
      return;
    }
    void api
      .meshPreview(meshId)
      .then(setPreview)
      .catch((e) => {
        setPreview(null);
        setLoadError(e instanceof Error ? e.message : String(e));
      });
  }, [meshId]);

  const generateMesh = async () => {
    if (!segmentationId) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const created = await api.createMesh(segmentationId, {
        formats: ["stl", "obj"],
        decimation,
        surface_closing_mm: surfaceClosingMm,
        surface_smoothing_mm: surfaceSmoothingMm,
        smoothing_iterations: smoothingIterations,
      });
      const finished = await waitForJob(created.job_id, (j) => {
        setJob(j);
        setMessage(`mesh: ${j.status} (${j.progress}%)`);
      });
      setJob(finished);
      if (finished.status === "failed") {
        setError(finished.error_summary ?? "mesh generation failed");
      } else {
        setMessage("Mesh generated and QA-computed.");
        const list = await api.listMeshes(segmentationId);
        setMeshes(list);
        if (list.length > 0) setMeshId(list[list.length - 1].mesh_id);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const exportMeshFile = async (format: "stl" | "obj") => {
    if (!caseId) return;
    const arts = await api.listArtifacts({ case_id: caseId, kind: `mesh_${format}` });
    if (arts.length === 0) {
      setError(`No ${format.toUpperCase()} artifact yet — generate a mesh first.`);
      return;
    }
    await api.downloadArtifact(arts[0].artifact_id, `mesh-${meshId ?? "export"}.${format}`);
  };

  if (!caseId) {
    return (
      <div className="page">
        <div className="empty">Open a project on the dashboard first.</div>
      </div>
    );
  }
  if (seriesList.length === 0) {
    return (
      <div className="page">
        <div className="empty">
          {loadError ?? "No series yet — import a DICOM series and segment it first."}
        </div>
      </div>
    );
  }

  const qa = activeMesh?.qa_report ?? null;

  return (
    <div className="page">
      <div className="stack">
        <div>
          <h1 style={{ color: "var(--navy)", marginBottom: 4 }}>Mesh Inspection</h1>
          <p className="muted" style={{ marginTop: 0 }}>
            Anato3D · research/education prototype only.
          </p>
        </div>

        {error && <div className="notice error">{error}</div>}
        {message && !error && <div className="notice info">{message}</div>}

        <div className="card">
          <div className="row" style={{ gap: 12, flexWrap: "wrap" }}>
            <label className="small">
              Series{" "}
              <select
                value={seriesId ?? ""}
                onChange={(e) => setSeriesId(e.target.value)}
                style={{ padding: "6px 8px" }}
              >
                {seriesList.map((s) => (
                  <option key={s.series_id} value={s.series_id}>
                    {s.modality} · {s.slice_count ?? "?"} slices · {s.series_id.slice(0, 8)}
                  </option>
                ))}
              </select>
            </label>
            <label className="small">
              Source segmentation{" "}
              <select
                value={segmentationId ?? ""}
                onChange={(e) => setSegmentationId(e.target.value)}
                style={{ padding: "6px 8px" }}
              >
                {segmentations.length === 0 && <option value="">none — segment first</option>}
                {segmentations.map((s) => (
                  <option key={s.segmentation_id} value={s.segmentation_id}>
                    {s.label_name} · rev {s.revision} · {s.method}
                  </option>
                ))}
              </select>
            </label>
            <label className="small">
              Decimation{" "}
              <input
                type="range"
                min={0}
                max={90}
                step={5}
                value={decimation * 100}
                onChange={(e) => setDecimation(Number(e.target.value) / 100)}
              />{" "}
              <span className="mono">{Math.round(decimation * 100)}%</span>
            </label>
            <label
              className="small"
              title="Morphological closing radius in mm: bridges gaps narrower than twice this radius (a threshold head mask is a hollow shell). 0 keeps thin openings."
            >
              Close gaps (mm){" "}
              <input
                type="range"
                min={0}
                max={20}
                step={0.5}
                value={surfaceClosingMm}
                onChange={(e) => setSurfaceClosingMm(Number(e.target.value))}
              />{" "}
              <span className="mono">{surfaceClosingMm.toFixed(1)}</span>
            </label>
            <label
              className="small"
              title="Gaussian sigma (mm) applied to the signed distance field before extraction; removes the voxel staircase without the volume loss of vertex smoothing. 0 keeps the binary surface."
            >
              Surface smoothing (mm){" "}
              <input
                type="range"
                min={0}
                max={10}
                step={0.2}
                value={surfaceSmoothingMm}
                onChange={(e) => setSurfaceSmoothingMm(Number(e.target.value))}
              />{" "}
              <span className="mono">{surfaceSmoothingMm.toFixed(1)}</span>
            </label>
            <label
              className="small"
              title="Taubin (λ|μ) passes on the extracted vertices: polishes remaining facets at almost constant volume. 0 disables vertex smoothing."
            >
              Taubin passes{" "}
              <input
                type="range"
                min={0}
                max={50}
                step={1}
                value={smoothingIterations}
                onChange={(e) => setSmoothingIterations(Number(e.target.value))}
              />{" "}
              <span className="mono">{smoothingIterations}</span>
            </label>
            <button
              className="btn primary"
              onClick={() => void generateMesh()}
              disabled={!segmentationId || busy}
            >
              {busy ? "Generating…" : "Generate mesh"}
            </button>
            {job && <Badge status={job.status} />}
          </div>
        </div>

        <div className="panel">
          <h3>3D Viewport</h3>
          <div className="body">
            <MeshViewport preview={preview} loading={busy} />
            <p className="small muted" style={{ marginBottom: 0, marginTop: 8 }}>
              Drag to rotate · shift-drag or right-drag to pan · wheel to zoom. Vertices are LPS mm,
              traced back to the source mask and its geometry sidecar.
            </p>
          </div>
        </div>

        {meshes.length > 0 && (
          <div className="panel">
            <h3>Meshes</h3>
            <div className="body">
              <table className="data">
                <thead>
                  <tr>
                    <th>Format</th>
                    <th>Vertices</th>
                    <th>Faces</th>
                    <th>Watertight</th>
                    <th>Volume (mm³)</th>
                    <th>Created</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {meshes.map((m) => (
                    <tr
                      key={m.mesh_id}
                      className={`selectable${m.mesh_id === meshId ? " selected" : ""}`}
                      onClick={() => setMeshId(m.mesh_id)}
                    >
                      <td className="mono">{m.format}</td>
                      <td className="mono">{m.vertex_count ?? "—"}</td>
                      <td className="mono">{m.face_count ?? "—"}</td>
                      <td>
                        <Badge status={m.watertight ? "pass" : "warning"}>
                          {m.watertight ? "watertight" : "open surface"}
                        </Badge>
                      </td>
                      <td className="mono">{m.mesh_volume_mm3?.toFixed(1) ?? "—"}</td>
                      <td className="small">{new Date(m.created_at).toLocaleString()}</td>
                      <td className="mono small">{m.mesh_id.slice(0, 8)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {qa && (
          <div className="panel">
            <h3>Mesh QA</h3>
            <div className="body">
              <dl>
                <dt>Surface area</dt>
                <dd className="mono">{String(qa.surface_area_mm2 ?? "—")} mm²</dd>
                <dt>Enclosed volume</dt>
                <dd className="mono">{String(qa.volume_mm3 ?? "—")} mm³</dd>
                <dt>Degenerate faces</dt>
                <dd className="mono">{String(qa.degenerate_faces ?? "—")}</dd>
                <dt>Connected components</dt>
                <dd className="mono">{String(qa.connected_components ?? "—")}</dd>
                <dt>Bounds (mm)</dt>
                <dd className="mono">
                  {Array.isArray(qa.bounds_min_mm) && Array.isArray(qa.bounds_max_mm)
                    ? `[${(qa.bounds_min_mm as number[]).map((v) => v.toFixed(1))}] … [${(
                        qa.bounds_max_mm as number[]
                      ).map((v) => v.toFixed(1))}]`
                    : "—"}
                </dd>
              </dl>
              {Array.isArray(qa.warnings) && (qa.warnings as string[]).length > 0 ? (
                <div className="notice warning">
                  {(qa.warnings as string[]).map((w) => (
                    <div key={w}>{w}</div>
                  ))}
                </div>
              ) : (
                <div className="notice ok">No mesh warnings.</div>
              )}
            </div>
          </div>
        )}

        <div className="panel">
          <h3>Export</h3>
          <div className="body">
            <div className="row" style={{ gap: 8 }}>
              <button
                className="btn primary"
                onClick={() => void exportMeshFile("stl")}
                disabled={!activeMesh || !activeSeg}
              >
                Export STL
              </button>
              <button
                className="btn"
                onClick={() => void exportMeshFile("obj")}
                disabled={!activeMesh || !activeSeg}
              >
                Export OBJ
              </button>
              <span className="small muted">
                Downloads are served from the artifact store with full lineage (source mask +
                processing settings).
              </span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
