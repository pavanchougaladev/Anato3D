import { useCallback, useEffect, useMemo, useState } from "react";
import {
  api,
  waitForJob,
  type Axis,
  type Job,
  type Measurement,
  type ModelInfo,
  type Segmentation,
  type Series,
  type Stroke,
  type VolumeGeometry,
} from "../api/client";
import { Badge } from "../components/Badge";
import SliceViewport, { type Crosshair } from "../imaging-viewer/SliceViewport";

/** Segmentation editor: series picker, slice viewer, revisions and manual
 *  brush/erase corrections saved as new revisions (flow sections 5-6).
 *
 *  Editing always creates a new revision; the automated prediction is kept. */
export default function SegmentationEditor({ caseId }: { caseId: string }) {
  const [seriesList, setSeriesList] = useState<Series[]>([]);
  const [seriesId, setSeriesId] = useState<string | null>(null);
  const [volume, setVolume] = useState<VolumeGeometry | null>(null);
  const [segmentations, setSegmentations] = useState<Segmentation[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [measurements, setMeasurements] = useState<Measurement[]>([]);
  const [job, setJob] = useState<Job | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  // Slice navigation + brush state.
  const [axis, setAxis] = useState<Axis>("axial");
  const [sliceIndex, setSliceIndex] = useState(0);
  const [crosshair, setCrosshair] = useState<Crosshair>({
    axial: { x: 32, y: 32 },
    coronal: { x: 32, y: 4 },
    sagittal: { x: 32, y: 4 },
  });
  const [brushRadius, setBrushRadius] = useState(4);
  const [erase, setErase] = useState(false);
  const [pendingStrokes, setPendingStrokes] = useState<Stroke[]>([]);

  const [organ, setOrgan] = useState("spleen");
  const [method, setMethod] = useState<"baseline" | "ai">("baseline");

  // Foundation model selection (vista3d | nv-segment-ct | monai-physio).
  const [models, setModels] = useState<ModelInfo[]>([]);
  const [modelId, setModelId] = useState<string | null>(null);
  const [classIndex, setClassIndex] = useState<number | null>(null);

  const foundationModels = useMemo(
    () => models.filter((m) => ["vista3d", "nv-segment-ct", "monai-physio"].includes(m.name)),
    [models]
  );
  const selectedModel = useMemo(
    () => (modelId ? models.find((m) => m.name === modelId) ?? null : null),
    [models, modelId]
  );

  const activeSeg = useMemo(
    () => segmentations.find((s) => s.segmentation_id === activeId) ?? null,
    [segmentations, activeId]
  );

  /* ---------------------------------------------------------- data load -- */

  const refreshSegmentations = useCallback(async (sid: string) => {
    try {
      const list = await api.listSegmentations(sid);
      setSegmentations(list);
      setActiveId((prev) => {
        if (prev && list.some((s) => s.segmentation_id === prev)) return prev;
        return list.length > 0 ? list[list.length - 1].segmentation_id : null;
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    if (!caseId) return;
    void api
      .caseSeries(caseId)
      .then((list) => {
        setSeriesList(list);
        if (list.length > 0) setSeriesId(list[0].series_id);
      })
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
    // Model registry for the AI method picker (foundation models are always
    // listed, availability reflects downloaded weights + deps).
    void api
      .listModels()
      .then((list) => {
        setModels(list);
        setModelId((prev) => {
          if (prev) return prev;
          const firstAvailable = list.find(
            (m) => ["vista3d", "nv-segment-ct", "monai-physio"].includes(m.name) && m.available
          );
          return firstAvailable ? firstAvailable.name : null;
        });
      })
      .catch(() => setModels([]));
  }, [caseId]);

  useEffect(() => {
    if (!seriesId) return;
    setSegmentations([]);
    setActiveId(null);
    setPendingStrokes([]);
    setSliceIndex(0);
    void api
      .seriesVolume(seriesId)
      .then(setVolume)
      .catch(() => setVolume(null));
    void refreshSegmentations(seriesId);
  }, [seriesId, refreshSegmentations]);

  useEffect(() => {
    if (!activeId) {
      setMeasurements([]);
      return;
    }
    void api
      .measurements(activeId)
      .then(setMeasurements)
      .catch(() => setMeasurements([]));
  }, [activeId]);

  /* ------------------------------------------------------------- actions -- */

  const runSegmentation = async () => {
    if (!seriesId) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const created = await api.segment(seriesId, {
        method,
        organ,
        // Foundation model id only applies to the AI path; the backend falls
        // back to TorchScript model_path when model_id is absent.
        model_id: method === "ai" ? modelId : null,
        class_index: method === "ai" && modelId ? classIndex : null,
      });
      const finished = await waitForJob(created.job_id, (j) => {
        setJob(j);
        setMessage(`${j.job_type}: ${j.status} (${j.progress}%)`);
      });
      setJob(finished);
      if (finished.status === "failed") {
        setError(finished.error_summary ?? "segmentation failed");
      } else {
        setMessage(
          `Segmentation complete: ${organ} via ${String(finished.result?.method ?? method)}.`
        );
        await refreshSegmentations(seriesId);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const saveCorrections = async () => {
    if (!activeId || pendingStrokes.length === 0) return;
    setBusy(true);
    setError(null);
    try {
      const created = await api.editSegmentation(activeId, pendingStrokes);
      const finished = await waitForJob(created.job_id, (j) => setJob(j));
      setJob(finished);
      if (finished.status === "failed") {
        setError(finished.error_summary ?? "correction failed");
      } else {
        setMessage(`Saved revision ${String(finished.result?.revision ?? "?")} (original preserved).`);
        setPendingStrokes([]);
        await refreshSegmentations(seriesId!);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  /* --------------------------------------------------------------- render -- */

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
        <div className="empty">No series yet — import a DICOM series first.</div>
      </div>
    );
  }

  const sliceCount =
    volume?.slice_count ?? seriesList.find((s) => s.series_id === seriesId)?.slice_count ?? 1;

  const geometryInfo = volume
    ? {
        shape: volume.shape_ksji as [number, number, number],
        origin: (volume.geometry["origin_xyz_mm"] as number[]) ?? [0, 0, 0],
        spacing: (volume.geometry["spacing_xyz_mm"] as number[]) ?? [1, 1, 1],
      }
    : null;

  const sliceUrl = seriesId
    ? api.sliceUrl(seriesId, { axis, index: sliceIndex })
    : null;
  const overlayUrl = activeSeg
    ? api.overlayUrl(activeSeg.segmentation_id, { axis, index: sliceIndex })
    : null;

  return (
    <div className="page">
      <div className="stack">
        <div>
          <h1 style={{ color: "var(--navy)", marginBottom: 4 }}>Segmentation Editor</h1>
          <p className="muted" style={{ marginTop: 0 }}>
            Anato3D · research/education prototype only — outputs are not clinically validated.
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
                    {s.modality} · {s.slice_count ?? "?"} slices ·{" "}
                    {s.series_description ?? s.series_id.slice(0, 8)}
                  </option>
                ))}
              </select>
            </label>
            <label className="small">
              Method{" "}
              <select
                value={method}
                onChange={(e) => {
                  const next = e.target.value as "baseline" | "ai";
                  setMethod(next);
                  if (next === "baseline") setModelId(null);
                }}
                style={{ padding: "6px 8px" }}
              >
                <option value="baseline">baseline (threshold + cleanup)</option>
                <option value="ai">ai (foundation model / TorchScript)</option>
              </select>
            </label>
            {method === "ai" && (
              <label className="small">
                Model{" "}
                <select
                  value={modelId ?? ""}
                  onChange={(e) => {
                    setModelId(e.target.value || null);
                    setClassIndex(null); // reset per-model class selection
                  }}
                  style={{ padding: "6px 8px" }}
                >
                  <option value="">none — use model_path</option>
                  {foundationModels.map((m) => (
                    <option key={m.name} value={m.name}>
                      {m.name} {m.available ? "· ready" : "· weights not downloaded"}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {method === "ai" && modelId && (
              <label className="small">
                Class index{" "}
                <input
                  type="number"
                  min={0}
                  value={classIndex ?? ""}
                  placeholder="all"
                  onChange={(e) =>
                    setClassIndex(e.target.value === "" ? null : Number(e.target.value))
                  }
                  style={{ padding: "6px 8px", width: 70 }}
                  aria-label="Class index for multi-structure output"
                />
              </label>
            )}
            <label className="small">
              Organ{" "}
              <input
                type="text"
                value={organ}
                onChange={(e) => setOrgan(e.target.value)}
                style={{ padding: "6px 8px", width: 100 }}
                aria-label="Target organ"
              />
            </label>
            <button className="btn primary" onClick={() => void runSegmentation()} disabled={busy}>
              {busy ? "Working…" : "Run segmentation"}
            </button>
            {job && <Badge status={job.status} />}
          </div>
          {method === "ai" && selectedModel && !selectedModel.available && (
            <p className="small muted" style={{ marginBottom: 0, marginTop: 8 }}>
              {selectedModel.name}: {selectedModel.notes}
            </p>
          )}
          {!volume && (
            <p className="small muted" style={{ marginBottom: 0, marginTop: 8 }}>
              This series has no reconstructed volume yet — segmentation requires reconstruction
              (Import → Reconstruct).
            </p>
          )}
        </div>

        <div className="panel">
          <h3>Revisions</h3>
          <div className="body">
            {segmentations.length === 0 ? (
              <div className="empty">
                No segmentations yet. Run a segmentation to create revision 1.
              </div>
            ) : (
              <table className="data">
                <thead>
                  <tr>
                    <th>Revision</th>
                    <th>Label</th>
                    <th>Method</th>
                    <th>Volume (mm³)</th>
                    <th>Created</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {[...segmentations]
                    .sort((a, b) => a.revision - b.revision)
                    .map((s) => (
                      <tr
                        key={s.segmentation_id}
                        className={`selectable${s.segmentation_id === activeId ? " selected" : ""}`}
                        onClick={() => setActiveId(s.segmentation_id)}
                      >
                        <td className="mono">rev {s.revision}</td>
                        <td>{s.label_name}</td>
                        <td>{s.method}</td>
                        <td className="mono">{s.volume_mm3?.toFixed(1) ?? "—"}</td>
                        <td className="small">{new Date(s.created_at).toLocaleString()}</td>
                        <td>
                          {s.segmentation_id === activeId && <Badge status="accepted">active</Badge>}
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
            )}
          </div>
        </div>

        <div className="panel">
          <h3>Slice viewer</h3>
          <div className="body">
            {!volume ? (
              <div className="empty">Reconstruct the volume to browse slices.</div>
            ) : (
              <>
                <div className="toolbar">
                  <label>
                    View
                    <select value={axis} onChange={(e) => setAxis(e.target.value as Axis)}>
                      <option value="axial">axial</option>
                      <option value="coronal">coronal</option>
                      <option value="sagittal">sagittal</option>
                    </select>
                  </label>
                  <label>
                    Slice
                    <input
                      type="range"
                      min={0}
                      max={Math.max(sliceCount - 1, 0)}
                      value={sliceIndex}
                      onChange={(e) => setSliceIndex(Number(e.target.value))}
                    />
                    <span className="mono">
                      {sliceIndex + 1}/{sliceCount}
                    </span>
                  </label>
                  <label>
                    Brush radius (mm)
                    <input
                      type="range"
                      min={1}
                      max={20}
                      value={brushRadius}
                      onChange={(e) => setBrushRadius(Number(e.target.value))}
                    />
                    <span className="mono">{brushRadius}</span>
                  </label>
                  <label>
                    <input
                      type="checkbox"
                      checked={erase}
                      onChange={(e) => setErase(e.target.checked)}
                    />{" "}
                    Erase (instead of paint)
                  </label>
                </div>

                <div className="viewer-grid single">
                  <SliceViewport
                    axis={axis}
                    index={sliceIndex}
                    sliceUrl={sliceUrl}
                    overlayUrl={overlayUrl}
                    crosshair={crosshair}
                    geometry={geometryInfo}
                    label={`${axis} ${activeSeg ? `· ${activeSeg.label_name} rev${activeSeg.revision}` : "· no overlay"}`}
                    onCrosshairMove={(movedAxis, x, y) => {
                      setCrosshair((prev) => ({ ...prev, [movedAxis]: { x, y } }));
                      // Click = one brush stroke on this slice. SliceViewport
                      // reports x along the image width (i / column axis) and
                      // y along the height (j / row axis for axial).
                      const spacing = geometryInfo?.spacing ?? [1, 1, 1];
                      const u = y; // row index (plane axis 0)
                      const v = x; // column index (plane axis 1)
                      setPendingStrokes((prev) => [
                        ...prev,
                        {
                          axis,
                          index: sliceIndex,
                          points: [[u, v]],
                          radius_mm: brushRadius,
                          spacing_uv_mm: [spacing[1], spacing[0]],
                          value: erase ? 0 : 1,
                        },
                      ]);
                    }}
                    onIndexChange={(changedAxis, next) => {
                      void changedAxis;
                      setSliceIndex(Math.max(0, Math.min(next, sliceCount - 1)));
                    }}
                  />
                </div>

                <div className="row" style={{ marginTop: 8, gap: 8, flexWrap: "wrap" }}>
                  <Badge status={pendingStrokes.length > 0 ? "warning" : "neutral"}>
                    {pendingStrokes.length} pending stroke(s)
                  </Badge>
                  <button
                    className="btn primary"
                    disabled={!activeSeg || pendingStrokes.length === 0 || busy}
                    onClick={() => void saveCorrections()}
                  >
                    Save corrections as new revision
                  </button>
                  <button
                    className="btn"
                    disabled={pendingStrokes.length === 0}
                    onClick={() => setPendingStrokes([])}
                  >
                    Discard pending strokes
                  </button>
                  {activeSeg && (
                    <span className="small muted">
                      Editing {activeSeg.label_name} rev{activeSeg.revision} — the original
                      prediction is preserved.
                    </span>
                  )}
                </div>
              </>
            )}
          </div>
        </div>

        {activeSeg && measurements.length > 0 && (
          <div className="panel">
            <h3>Measurements</h3>
            <div className="body">
              <table className="data">
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>Value</th>
                    <th>Unit</th>
                    <th>Method</th>
                  </tr>
                </thead>
                <tbody>
                  {measurements.map((m) => (
                    <tr key={m.measurement_id}>
                      <td>{m.measurement_name}</td>
                      <td className="mono">{m.value.toFixed(2)}</td>
                      <td className="mono">{m.unit}</td>
                      <td className="small">{m.method}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
