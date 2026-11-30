"""FastAPI application factory.

Wires routes, the optional API-key guard and the embedded worker used by the
local prototype (the same worker also runs standalone as a separate process).
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend.api.routes.core import router
from backend.api.routes.viewer import router as viewer_router
from backend.config import get_settings
from backend.database.session import init_db

logger = logging.getLogger("anato3d.api")

DESCRIPTION = """
Anato3D research prototype API.

Pipeline: DICOM import -> geometry QA -> volume reconstruction ->
segmentation (with manual revision) -> mesh + QA -> validation/export.

Research/education use only; not a medical device.
"""


def create_app(*, start_worker: bool | None = None) -> FastAPI:
    settings = get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        init_db()
        settings.ensure_directories()
        worker = None
        run_worker = settings.run_worker_in_process if start_worker is None else start_worker
        if run_worker:
            from backend.jobs.worker import EmbeddedWorker

            worker = EmbeddedWorker()
            worker.start()
            logger.info("embedded job worker started")
        try:
            yield
        finally:
            if worker is not None:
                worker.stop()

    app = FastAPI(
        title="Anato3D API",
        description=DESCRIPTION,
        version="1.0.0",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(router)
    app.include_router(viewer_router)

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok"}

    # Serve the built frontend from the same origin so the whole app lives at
    # one URL (http://127.0.0.1:8000). API routes above take precedence.
    dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if dist.is_dir():
        app.mount("/", StaticFiles(directory=str(dist), html=True), name="frontend")

    return app


app = create_app()
