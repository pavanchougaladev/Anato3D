import { useEffect, useState } from "react";
import { api, type Case } from "../api/client";
import { Badge } from "../components/Badge";

interface DashboardProps {
  onOpen: (caseId: string) => void;
}

/** Projects dashboard: recent cases, create project, empty/error states. */
export default function Dashboard({ onOpen }: DashboardProps) {
  const [cases, setCases] = useState<Case[]>([]);
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);

  const refresh = async () => {
    setLoading(true);
    try {
      setCases(await api.listCases());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void refresh();
  }, []);

  const createCase = async () => {
    if (!name.trim()) return;
    setBusy(true);
    try {
      const created = await api.createCase(name.trim());
      setName("");
      onOpen(created.case_id);
      // Automatically switch to import view so the user can immediately drop their files
      // onOpen opens the case
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const removeCase = async (caseId: string, displayName: string) => {
    if (!window.confirm(`Delete case "${displayName}" and all stored artifacts? This cannot be undone.`)) {
      return;
    }
    try {
      await api.deleteCase(caseId);
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <div className="page">
      <div className="stack">
        <div>
          <h1 style={{ color: "var(--navy)", marginBottom: 4 }}>Anato3D</h1>
          <p className="muted" style={{ marginTop: 0 }}>
            DICOM → 3D anatomical reconstruction · research/education prototype only.
          </p>
        </div>

        {error && <div className="notice error">{error}</div>}

        <div className="card">
          <div className="row">
            <input
              className="grow"
              type="text"
              placeholder="New project name (e.g. Spleen CT — Case 01)"
              value={name}
              onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && void createCase()}
              aria-label="New project name"
              style={{ padding: "8px 10px", border: "1px solid var(--border)", borderRadius: 4 }}
            />
            <button className="btn primary" onClick={() => void createCase()} disabled={busy || !name.trim()}>
              Create project
            </button>
          </div>
        </div>

        <div className="panel">
          <h3>Recent projects</h3>
          <div className="body">
            {loading ? (
              <div className="empty">Loading…</div>
            ) : cases.length === 0 ? (
              <div className="empty">
                No projects yet. Create one above, then import a de-identified DICOM series.
              </div>
            ) : (
              <table className="data">
                <thead>
                  <tr>
                    <th>Project</th>
                    <th>Case ID</th>
                    <th>Anonymization</th>
                    <th>Created</th>
                    <th aria-label="Actions" />
                  </tr>
                </thead>
                <tbody>
                  {cases.map((c) => (
                    <tr key={c.case_id} className="selectable" onClick={() => onOpen(c.case_id)}>
                      <td>{c.display_name}</td>
                      <td className="mono">{c.case_id.slice(0, 8)}…</td>
                      <td>
                        <Badge status="neutral">{c.anonymization_status}</Badge>
                      </td>
                      <td className="small">{new Date(c.created_at).toLocaleString()}</td>
                      <td>
                        <button
                          className="btn danger"
                          onClick={(e) => {
                            e.stopPropagation();
                            void removeCase(c.case_id, c.display_name);
                          }}
                        >
                          Delete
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
