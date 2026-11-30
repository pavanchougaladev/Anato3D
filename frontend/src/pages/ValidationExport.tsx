import { useCallback, useEffect, useMemo, useState } from "react";
import {
  api,
  saveBlob,
  waitForJob,
  type Artifact,
  type Job,
  type Segmentation,
  type Series,
  type ValidationRun,
} from "../api/client";
import { Badge } from "../components/Badge";

interface ValidationRow {
  run: ValidationRun;
  job: Job;
}

/** Validation & export: reference-comparison metrics (Dice/IoU/HD95/ASD),
 *  measured-report history and downloadable artifacts (flow section 8). */
export default function ValidationExport({ caseId }: { caseId: string }) {
  const [seriesList, setSeriesList] = useState<Series[]>([]);
  const [seriesId, setSeriesId] = useState<string | null>(null);
  const [segmentations, setSegmentations] = useState<Segmentation[]>([]);
  const [segmentationId, setSegmentationId] = useState<string | null>(null);
  const [artifacts, setArtifacts] = useState<Artifact[]>([]);
  const [rows, setRows] = useState<ValidationRow[]>([]);
  const [referencePath, setReferencePath] = useState("");
  const [referenceId, setReferenceId] = useState("");
  const [job, setJob] = useState<Job | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const refreshArtifacts = useCallback(() => {
    if (!caseId) return;
    void api
      .listArtifacts({ case_id: caseId })
      .then(setArtifacts)
      .catch(() => setArtifacts([]));
  }, [caseId]);

  const refreshValidations = useCallback(async () => {
    if (!caseId) return;
    try {
      const jobs = await api.listJobs({ case_id: caseId });
      const validateJobs = jobs.filter((j) => j.job_type === "validate");
      const collected: ValidationRow[] = [];
      for (const j of validateJobs) {
        const runs = await api.jobValidation(j.job_id);
        for (const run of runs) collected.push({ run, job: j });
      }
      collected.sort((a, b) => b.run.created_at.localeCompare(a.run.created_at));
      setRows(collected);
    } catch {
      setRows([]);
    }
  }, [caseId]);

  useEffect(() => {
    if (!caseId) return;
    refreshArtifacts();
    void refreshValidations();
    void api
      .caseSeries(caseId)
      .then((list) => {
        setSeriesList(list);
        if (list.length > 0) setSeriesId(list[0].series_id);
      })
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, [caseId, refreshArtifacts, refreshValidations]);

  useEffect(() => {
    if (!seriesId) return;
    setSegmentations([]);
    setSegmentationId(null);
    void api
      .listSegmentations(seriesId)
      .then((list) => {
        setSegmentations(list);
        if (list.length > 0) setSegmentationId(list[list.length - 1].segmentation_id);
      })
      .catch(() => setSegmentations([]));
  }, [seriesId]);

  const runValidation = async () => {
    if (!segmentationId || !referencePath.trim()) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const created = await api.validate(
        segmentationId,
        referencePath.trim(),
        referenceId.trim() || undefined
      );
      const finished = await waitForJob(created.job_id, (j) => {
        setJob(j);
        setMessage(`validate: ${j.status} (${j.progress}%)`);
      });
      setJob(finished);
      if (finished.status === "failed") {
        setError(finished.error_summary ?? "validation failed");
      } else {
        setMessage("Validation complete — metrics below are measured, not assumed.");
        await refreshValidations();
        refreshArtifacts();
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const latest = rows[0] ?? null;

  const exportMetricsJson = () => {
    if (!latest) return;
    const payload = {
      case_id: caseId,
      segmentation_id: segmentationId,
      validation_id: latest.run.validation_id,
      reference_id: latest.run.reference_id,
      metrics: {
        dice_score: latest.run.dice_score,
        iou_score: latest.run.iou_score,
        hd95_mm: latest.run.hd95_mm,
        average_surface_distance_mm: latest.run.average_surface_distance_mm,
        volume_error_pct: latest.run.volume_error_pct,
        runtime_seconds: latest.run.runtime_seconds,
      },
      full_metrics: latest.run.metrics_json,
      note: "Anato3D research prototype — measured on this run; not clinically validated.",
    };
    saveBlob(
      new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" }),
      `validation-metrics-${caseId}.json`
    );
  };

  const downloadArtifact = (a: Artifact) => {
    void api.downloadArtifact(a.artifact_id, a.label.replace(/[^\w.-]+/g, "_") || a.artifact_id);
  };

  const fmt = (v: number | null | undefined, digits = 3, suffix = "") =>
    v === null || v === undefined || !Number.isFinite(v) ? "—" : `${v.toFixed(digits)}${suffix}`;

  const stats = useMemo(() => {
    if (rows.length === 0) return null;
    const dice = rows.map((r) => r.run.dice_score).filter((v): v is number => v !== null);
    if (dice.length === 0) return null;
    return {
      mean: dice.reduce((a, b) => a + b, 0) / dice.length,
      min: Math.min(...dice),
      max: Math.max(...dice),
      n: dice.length,
    };
  }, [rows]);

  if (!caseId) {
    return (
      <div className="page">
        <div className="empty">Open a project on the dashboard first.</div>
      </div>
    );
  }

  return (
    <div className="page">
      <div className="stack">
        <div>
          <h1 style={{ color: "var(--navy)", marginBottom: 4 }}>Validation & Export</h1>
          <p className="muted" style={{ marginTop: 0 }}>
            Anato3D · measured metrics only — research/education prototype, no clinical claims.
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
                    {s.modality} · {s.series_id.slice(0, 8)}
                  </option>
                ))}
              </select>
            </label>
            <label className="small">
              Segmentation{" "}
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
          </div>
          <div className="row" style={{ gap: 8, marginTop: 8, flexWrap: "wrap" }}>
            <input
              type="text"
              value={referencePath}
              onChange={(e) => setReferencePath(e.target.value)}
              placeholder="Reference mask path on server (NRRD)"
              style={{ flex: 1, minWidth: 240, padding: "6px 8px" }}
              aria-label="Reference mask path on server"
            />
            <input
              type="text"
              value={referenceId}
              onChange={(e) => setReferenceId(e.target.value)}
              placeholder="Reference ID (optional)"
              style={{ width: 180, padding: "6px 8px" }}
              aria-label="Reference ID"
            />
            <button
              className="btn primary"
              onClick={() => void runValidation()}
              disabled={!segmentationId || !referencePath.trim() || busy}
            >
              {busy ? "Validating…" : "Run validation"}
            </button>
            {job && <Badge status={job.status} />}
          </div>
          <p className="small muted" style={{ marginBottom: 0, marginTop: 8 }}>
            The reference mask must exist on the server and match the segmentation grid (same
            geometry sidecar). Single-case comparisons are reported as such.
          </p>
        </div>

        {latest ? (
          <div className="panel">
            <h3>Latest measured metrics</h3>
            <div className="body">
              <dl>
                <dt>Dice score</dt>
                <dd className="mono">{fmt(latest.run.dice_score)}</dd>
                <dt>IoU</dt>
                <dd className="mono">{fmt(latest.run.iou_score)}</dd>
                <dt>95th-percentile Hausdorff distance</dt>
                <dd className="mono">{fmt(latest.run.hd95_mm, 2, " mm")}</dd>
                <dt>Average surface distance</dt>
                <dd className="mono">{fmt(latest.run.average_surface_distance_mm, 2, " mm")}</dd>
                <dt>Volume error</dt>
                <dd className="mono">{fmt(latest.run.volume_error_pct, 2, " %")}</dd>
                <dt>Metric runtime</dt>
                <dd className="mono">{fmt(latest.run.runtime_seconds, 3, " s")}</dd>
              </dl>
              {stats && (
                <p className="small muted" style={{ marginBottom: 0 }}>
                  Across {stats.n} validation run(s): mean Dice {stats.mean.toFixed(3)} · min{" "}
                  {stats.min.toFixed(3)} · max {stats.max.toFixed(3)}
                </p>
              )}
              <div className="row" style={{ marginTop: 8 }}>
                <button className="btn" onClick={exportMetricsJson}>
                  Export metrics JSON
                </button>
              </div>
            </div>
          </div>
        ) : (
          <div className="panel">
            <h3>Latest measured metrics</h3>
            <div className="body">
              <div className="empty">No validation runs yet for this case.</div>
            </div>
          </div>
        )}

        {rows.length > 1 && (
          <div className="panel">
            <h3>Validation history</h3>
            <div className="body">
              <table className="data">
                <thead>
                  <tr>
                    <th>When</th>
                    <th>Reference</th>
                    <th>Dice</th>
                    <th>HD95 (mm)</th>
                    <th>Volume err (%)</th>
                    <th>Job</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map(({ run, job: j }) => (
                    <tr key={run.validation_id}>
                      <td className="small">{new Date(run.created_at).toLocaleString()}</td>
                      <td className="mono small">{run.reference_id ?? "—"}</td>
                      <td className="mono">{fmt(run.dice_score)}</td>
                      <td className="mono">{fmt(run.hd95_mm, 2)}</td>
                      <td className="mono">{fmt(run.volume_error_pct, 2)}</td>
                      <td>
                        <Badge status={j.status} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        <div className="panel">
          <h3>Exported artifacts</h3>
          <div className="body">
            {artifacts.length === 0 ? (
              <div className="empty">
                No artifacts yet — run the pipeline (import → reconstruct → segment → mesh) to
                produce volumes, masks, meshes and reports.
              </div>
            ) : (
              <table className="data">
                <thead>
                  <tr>
                    <th>Label</th>
                    <th>Kind</th>
                    <th>Size</th>
                    <th>Created</th>
                    <th>Download</th>
                  </tr>
                </thead>
                <tbody>
                  {artifacts.map((a) => (
                    <tr key={a.artifact_id}>
                      <td>{a.label}</td>
                      <td className="mono">{a.kind}</td>
                      <td className="mono">
                        {a.byte_size === null
                          ? "—"
                          : `${(a.byte_size / 1024).toFixed(1)} KiB`}
                      </td>
                      <td className="small">{new Date(a.created_at).toLocaleString()}</td>
                      <td>
                        <button
                          className="btn secondary small"
                          onClick={() => downloadArtifact(a)}
                        >
                          Download
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
