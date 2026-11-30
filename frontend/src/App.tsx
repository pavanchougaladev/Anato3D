import { useCallback, useState } from "react";
import { api } from "./api/client";
import Dashboard from "./pages/Dashboard";
import ImportPanel from "./components/ImportPanel";
import SegmentationEditor from "./pages/SegmentationEditor";
import MeshInspection from "./pages/MeshInspection";
import ValidationExport from "./pages/ValidationExport";

type View = "dashboard" | "import" | "segmentation" | "mesh" | "validation";

/** Root app: project dashboard, case routing, top bar. */
export default function App() {
  const [caseId, setCaseId] = useState<string | null>(null);
  const [view, setView] = useState<View>("dashboard");
  const [project, setProject] = useState<Awaited<ReturnType<typeof api.caseDetails>> | null>(null);
  const [selectedSeriesId, setSelectedSeriesId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const openCase = useCallback(async (id: string, targetView?: View) => {
    setCaseId(id);
    setSelectedSeriesId(null);
    if (targetView) {
      setView(targetView);
    }
    try {
      const p = await api.caseDetails(id);
      setProject(p);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setView("dashboard");
    }
  }, []);


  return (
    <div className="app">
      <header className="topbar">
        <div className="logo">Anato3D</div>
        <div className="topbar-right">
          {!caseId ? (
            <button className="btn" onClick={() => void setView("dashboard")}>
              Browse projects
            </button>
          ) : (
            <div>
              <span className="mono small" style={{ color: "var(--canvas)" }}>
                {project?.display_name ?? caseId}
              </span>
              <button
                className="btn danger small"
                onClick={() => {
                  if (
                    window.confirm(
                      `Delete case "${project?.display_name ?? caseId}" and all stored artifacts? This cannot be undone.`
                    )
                  ) {
                    void api.deleteCase(caseId!).then(() => {
                      setCaseId(null);
                      setView("dashboard");
                      setProject(null);
                    });
                  }
                }}
              >
                Delete
              </button>
            </div>
          )}
        </div>
      </header>

      <nav className="sidenav">
        <button
          className={view === "dashboard" ? "active" : ""}
          onClick={() => void setView("dashboard")}
        >
          Dashboard
        </button>
        <button
          className={view === "import" ? "active" : ""}
          onClick={() => void setView("import")}
        >
          Import
        </button>
        <button
          className={view === "segmentation" ? "active" : ""}
          onClick={() => void setView("segmentation")}
        >
          Segmentation
        </button>
        <button
          className={view === "mesh" ? "active" : ""}
          onClick={() => void setView("mesh")}
        >
          Mesh
        </button>
        <button
          className={view === "validation" ? "active" : ""}
          onClick={() => void setView("validation")}
        >
          Validation & Export
        </button>
      </nav>

      <main className="main">
        {error && view !== "dashboard" && (
          <div style={{ padding: "var(--sp3) var(--sp5)" }}>
            <div className="notice error">{error}</div>
          </div>
        )}
        {view === "dashboard" && (
          <Dashboard onOpen={(id) => openCase(id, "import")} />
        )}
        {view === "import" && (
          <ImportPanel
            caseId={caseId ?? ""}
            onImported={() => void openCase(caseId ?? "")}
            selectedSeriesId={selectedSeriesId}
            onSelectSeries={setSelectedSeriesId}
          />
        )}
        {view === "segmentation" && (
          <SegmentationEditor caseId={caseId ?? ""} />
        )}
        {view === "mesh" && (
          <MeshInspection caseId={caseId ?? ""} />
        )}
        {view === "validation" && (
          <ValidationExport caseId={caseId ?? ""} />
        )}
      </main>
    </div>
  );
}