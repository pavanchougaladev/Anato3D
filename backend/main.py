"""Entry point for `uvicorn backend.main:app` (local demo).

Run the API with the embedded worker:

    uvicorn backend.main:app --host 127.0.0.1 --port 8000

Worker-only process (production-shaped topology):

    python -m backend.jobs.worker
    ANATO3D_RUN_WORKER=0 uvicorn backend.main:app
"""

from backend.api.app import app

__all__ = ["app"]
