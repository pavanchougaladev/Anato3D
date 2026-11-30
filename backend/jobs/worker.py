"""Background job worker (TRD section 10: separate worker, queue semantics).

Polls the processing_jobs table for queued jobs, claims one by flipping it to
`running` through the state machine, and executes its handler in this
process. Long work therefore never blocks API request threads (FR: long tasks
execute outside request/response threads).

Run as a separate process:

    python -m backend.jobs.worker

The API can also embed one worker thread for the local prototype
(ANATO3D_RUN_WORKER=1, the default).
"""

from __future__ import annotations

import logging
import threading
import time

from sqlalchemy import select

from backend.config import get_settings
from backend.database.models import ProcessingJob
from backend.database.session import session_scope
from backend.jobs import state_machine as sm
from backend.jobs.handlers import JobContext, run_job

logger = logging.getLogger("anato3d.worker")


def claim_next_job() -> str | None:
    """Atomically claim one queued job; returns its job_id or None."""
    with session_scope() as session:
        job = session.execute(
            select(ProcessingJob)
            .where(ProcessingJob.status == sm.STATE_QUEUED)
            .order_by(ProcessingJob.created_at)
        ).scalars().first()
        if job is None:
            return None
        sm.assert_transition(job.status, sm.STATE_RUNNING)
        job.status = sm.STATE_RUNNING
        from backend.database.models import utcnow

        job.started_at = utcnow()
        job.progress = 0
        session.commit()
        return job.job_id


def execute_job(job_id: str) -> None:
    """Run one claimed job to a terminal state."""
    with session_scope() as session:
        job = session.get(ProcessingJob, job_id)
        if job is None or job.status != sm.STATE_RUNNING:
            return
        case_id = job.case_id or ""
        ctx = JobContext(session=session, job=job, case_id=case_id)
        run_job(ctx)


def process_once() -> bool:
    """Claim and execute one job; True when a job was processed."""
    job_id = claim_next_job()
    if job_id is None:
        return False
    execute_job(job_id)
    return True


def worker_loop(poll_interval: float | None = None, max_iterations: int | None = None) -> None:
    """Poll forever (or up to max_iterations for tests)."""
    settings = get_settings()
    interval = poll_interval if poll_interval is not None else settings.worker_poll_interval
    iterations = 0
    while max_iterations is None or iterations < max_iterations:
        try:
            worked = process_once()
        except Exception:  # keep the loop alive; jobs record their own failures
            logger.exception("worker iteration failed")
            worked = False
        iterations += 1
        if not worked:
            time.sleep(interval)


class EmbeddedWorker:
    """Thread-based worker for the local prototype; start/stop with the app."""

    def __init__(self, poll_interval: float | None = None) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._poll_interval = poll_interval

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="anato3d-worker", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        settings = get_settings()
        interval = self._poll_interval if self._poll_interval is not None else settings.worker_poll_interval
        while not self._stop.is_set():
            try:
                worked = process_once()
            except Exception:
                logger.exception("embedded worker iteration failed")
                worked = False
            if not worked:
                self._stop.wait(interval)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None


def main() -> None:  # pragma: no cover - process entry point
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logger.info("anato3d worker starting (poll loop)")
    worker_loop()


if __name__ == "__main__":  # pragma: no cover
    main()
