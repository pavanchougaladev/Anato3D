import { useCallback, useEffect, useRef, useState } from "react";
import {
  api,
  waitForJob,
  type GeometryQA,
  type Job,
  type Series,
  type VolumeGeometry,
} from "../api/client";
import { Badge } from "../components/Badge";

interface ImportPanelProps {
  caseId: string;
  onImported: () => void;
  selectedSeriesId: string | null;
  onSelectSeries: (seriesId: string) => void;
}

type Stage = "idle" | "uploading" | "processing" | "done" | "error";

/** Upload, series table, geometry QA report and volume reconstruction
 *  (application flow steps 2-4: import → QA → reconstruct). */
export default function ImportPanel({
  caseId,
  onImported,
  selectedSeriesId,
  onSelectSeries,
}: ImportPanelProps) {
  const [stage, setStage] = useState<Stage>("idle");
  const [drag, setDrag] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const [series, setSeries] = useState<Series[]>([]);
  const [qa, setQa] = useState<GeometryQA | null>(null);
  const [volume, setVolume] = useState<VolumeGeometry | null>(null);
  const [reconBusy, setReconBusy] = useState(false);
  const [allowWarnings, setAllowWarnings] = useState(false);
  const [overrideReason, setOverrideReason] = useState("");
  const inputRef = useRef<HTMLInputElement | null>(null);

  const loadVolume = useCallback(async (seriesId: string) => {
    try {
      setVolume(await api.seriesVolume(seriesId));
    } catch {
      setVolume(null); // not reconstructed yet — not an error
    }
  }, []);

  const loadAllSeries = useCallback(async () => {
    if (!caseId) return;
    try {
      const list = await api.caseSeries(caseId);
      setSeries(list);
      if (list.length > 0 && (!selectedSeriesId || !list.some((s) => s.series_id === selectedSeriesId))) {
        onSelectSeries(list[0].series_id);
      }
    } catch {
      // not loaded
    }
  }, [caseId, onSelectSeries, selectedSeriesId]);

  useEffect(() => {
    void loadAllSeries();
  }, [caseId, loadAllSeries]);

  const handleFile = async (file: File) => {
    setError(null);
    setStage("uploading");
    setMessage(`Uploading ${file.name} (${(file.size / 1024 / 1024).toFixed(1)} MiB)…`);
    try {
      const created = await api.uploadImport(caseId, file);
      setStage("processing");
      const finished = await waitForJob(created.job_id, (j) => {
        setJob(j);
        setMessage(`${j.job_type}: ${j.status} (${j.progress}%)`);
      });
      setJob(finished);
      if (finished.status === "failed") {
        setStage("error");
        setError(finished.error_summary ?? "import failed");
        return;
      }
      const importId = String(finished.config?.import_id ?? "");
      const impSeries = await api.importSeries(importId);
      if (impSeries.length > 0) {
        onSelectSeries(impSeries[0].series_id);
      }
      await loadAllSeries();
      setStage("done");
      const counts = finished.result ?? {};
      setMessage(
        `Imported ${String(counts.file_count ?? "?")} file(s), ` +
          `${String(counts.parse_error_count ?? 0)} parse error(s), ` +
          `${String(counts.skipped_count ?? 0)} unsupported skipped.`
      );
      onImported();
    } catch (e) {
      setStage("error");
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  const selectSeries = async (seriesId: string) => {
    onSelectSeries(seriesId);
    try {
      setQa(await api.seriesQuality(seriesId));
    } catch {
      setQa(null);
    }
    await loadVolume(seriesId);
  };

  const reconstruct = async () => {
    if (!selectedSeriesId) return;
    setReconBusy(true);
    setError(null);
    try {
      const created = await api.reconstruct(selectedSeriesId, {
        allow_warnings: allowWarnings,
        override_reason: allowWarnings ? overrideReason || "documented override" : undefined,
      });
      const finished = await waitForJob(created.job_id, (j) => {
        setJob(j);
        setMessage(`reconstruct: ${j.status} (${j.progress}%)`);
      });
      setJob(finished);
      if (finished.status === "failed") {
        setError(finished.error_summary ?? "reconstruction failed");
      } else {
        setMessage(
          finished.status === "needs_review"
            ? "Volume reconstructed with geometry warnings — review the QA report before segmentation."
            : "Volume reconstructed. You can now run segmentation."
        );
        await loadVolume(selectedSeriesId);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setReconBusy(false);
    }
  };

  useEffect(() => {
    if (!selectedSeriesId) return;
    void api
      .seriesQuality(selectedSeriesId)
      .then(setQa)
      .catch(() => setQa(null));
    void loadVolume(selectedSeriesId);
  }, [selectedSeriesId, loadVolume]);

  if (!caseId) {
    return (
      <div className="page">
        <div className="empty">Create or open a project on the dashboard first.</div>
      </div>
    );
  }

  return (
    <div className="page">
      <div className="stack">
        <div>
          <h1 style={{ color: "var(--navy)", marginBottom: 4 }}>Import</h1>
          <p className="muted" style={{ marginTop: 0 }}>
            De-identified DICOM archives only · research/education prototype.
          </p>
        </div>

        <div
          className={`dropzone${drag ? " drag" : ""}`}
          onDragOver={(e) => {
            e.preventDefault();
            setDrag(true);
          }}
          onDragLeave={() => setDrag(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDrag(false);
            const file = e.dataTransfer.files?.[0];
            if (file) void handleFile(file);
          }}
        >
          <p>
            Drop a <strong>.zip</strong> DICOM archive here
          </p>
          <button className="btn primary" onClick={() => inputRef.current?.click()}>
            Choose folder / ZIP
          </button>
          <input
            ref={inputRef}
            type="file"
            accept=".zip,application/zip"
            style={{ display: "none" }}
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) void handleFile(file);
              e.target.value = "";
            }}
            aria-label="Choose DICOM ZIP archive"
          />
          <p className="small muted">Path-unsafe archives are rejected; parse errors are listed per file.</p>
        </div>

        {stage === "uploading" || stage === "processing" ? (
          <div className="notice info">
            <div className="row">
              <span className="grow">{message ?? "Working…"}</span>
              {job && <Badge status={job.status} />}
            </div>
            <div className="progress" style={{ marginTop: 8 }}>
              <div style={{ width: `${job?.progress ?? 5}%` }} />
            </div>
          </div>
        ) : null}

        {error && <div className="notice error">{error}</div>}
        {stage === "done" && message && !error && <div className="notice ok">{message}</div>}

        {series.length > 0 && (
          <div className="panel">
            <h3>Series inventory</h3>
            <div className="body">
              <table className="data">
                <thead>
                  <tr>
                    <th>Modality</th>
                    <th>Size</th>
                    <th>Slices</th>
                    <th>Geometry</th>
                    <th>Volume</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {series.map((s) => (
                    <tr
                      key={s.series_id}
                      className={`selectable${s.series_id === selectedSeriesId ? " selected" : ""}`}
                      onClick={() => void selectSeries(s.series_id)}
                    >
                      <td>{s.modality}</td>
                      <td className="mono">
                        {s.rows_count ?? "?"}×{s.columns_count ?? "?"}
                      </td>
                      <td>{s.slice_count ?? "?"}</td>
                      <td>
                        <Badge status={s.geometry_status} />
                      </td>
                      <td>{s.volume_path ? "reconstructed" : "—"}</td>
                      <td className="mono small">{s.series_id.slice(0, 8)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        {qa && (
          <div className="panel">
            <h3>
              Geometry QA · <Badge status={qa.status} />
            </h3>
            <div className="body">
              <SliceSpacingPlot positions={qa.slice_positions_mm} />
              {qa.checks.length === 0 ? (
                <div className="notice ok">No issues detected — series passed all geometry checks.</div>
              ) : (
                qa.checks.map((check) => (
                  <div key={check.check_id} className={`qa-check ${check.severity}`}>
                    <div className="title">
                      {check.severity === "blocking" ? "⛔" : check.severity === "warning" ? "⚠" : "ℹ"}{" "}
                      {check.title} <span className="mono muted small">({check.check_id})</span>
                    </div>
                    <dl>
                      <dt>Condition</dt>
                      <dd>{check.condition}</dd>
                      <dt>Impact</dt>
                      <dd>{check.impact}</dd>
                      <dt>Next action</dt>
                      <dd>{check.next_action}</dd>
                    </dl>
                  </div>
                ))
              )}
            </div>
          </div>
        )}

        {selectedSeriesId && (
          <div className="panel">
            <h3>Volume reconstruction</h3>
            <div className="body">
              {volume ? (
                <div className="notice ok">
                  Volume reconstructed · shape (k, j, i) ={" "}
                  <span className="mono">{volume.shape_ksji.join(" × ")}</span> · {volume.modality} ·{" "}
                  {volume.value_units}
                </div>
              ) : (
                <p className="muted small">
                  No volume yet. Reconstructing builds a geometry-preserving volume from the selected
                  series; blocked geometry must be fixed first.
                </p>
              )}
              {qa?.status === "warning" && (
                <label className="small" style={{ display: "block", margin: "8px 0" }}>
                  <input
                    type="checkbox"
                    checked={allowWarnings}
                    onChange={(e) => setAllowWarnings(e.target.checked)}
                  />{" "}
                  Override geometry warnings (documented reason required)
                  {allowWarnings && (
                    <input
                      type="text"
                      value={overrideReason}
                      onChange={(e) => setOverrideReason(e.target.value)}
                      placeholder="Override reason (kept in the job record)"
                      style={{ display: "block", width: "100%", marginTop: 4, padding: "6px 8px" }}
                      aria-label="Override reason"
                    />
                  )}
                </label>
              )}
              <button
                className="btn primary"
                disabled={reconBusy || qa?.status === "blocked"}
                onClick={() => void reconstruct()}
              >
                {reconBusy ? "Reconstructing…" : volume ? "Re-reconstruct volume" : "Reconstruct volume"}
              </button>
              {qa?.status === "blocked" && (
                <p className="small" style={{ color: "var(--error)", marginTop: 8 }}>
                  Reconstruction is disabled: geometry QA reports blocking issues.
                </p>
              )}
              {job && job.job_type === "reconstruct" && (
                <div style={{ marginTop: 8 }}>
                  <Badge status={job.status} />
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

/** Slice-spacing plot: physical positions along the series (flow step 4). */
function SliceSpacingPlot({ positions }: { positions: number[] }) {
  if (positions.length < 2) return null;
  const width = 560;
  const height = 90;
  const min = Math.min(...positions);
  const max = Math.max(...positions);
  const span = max - min || 1;
  const steps = positions.slice(1).map((p, idx) => p - positions[idx]);
  const medStep = [...steps].sort((a, b) => a - b)[Math.floor(steps.length / 2)] || 1;
  const threshold = medStep * 1.25;

  return (
    <div style={{ marginBottom: 12 }}>
      <div className="small muted" style={{ marginBottom: 4 }}>
        Slice positions (mm along plane normal); amber = gap &gt; 1.25× median spacing (
        {medStep.toFixed(2)} mm)
      </div>
      <svg width={width} height={height} role="img" aria-label="Slice spacing plot" style={{ maxWidth: "100%" }}>
        <rect x="0" y="0" width={width} height={height} fill="#171a20" rx="4" />
        {positions.map((p, idx) => {
          const x = 8 + ((p - min) / span) * (width - 16);
          const isGap = idx > 0 && positions[idx] - positions[idx - 1] > threshold;
          return (
            <line
              key={idx}
              x1={x}
              y1={12}
              x2={x}
              y2={height - 12}
              stroke={isGap ? "#a65d03" : "#147d83"}
              strokeWidth={isGap ? 2.5 : 1.5}
            />
          );
        })}
      </svg>
    </div>
  );
}
