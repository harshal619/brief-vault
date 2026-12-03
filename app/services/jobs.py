"""The polled job queue.

A plain Postgres table, claimed with FOR UPDATE SKIP LOCKED. No Redis, no
SQS — deliberate, see CLAUDE.md.

The worker runs OUTSIDE per-request tenant context, so it cannot use
tenant_session(). It connects as the owner and sets tenant context per job
from the job's own tenant_id. `jobs` itself has no RLS for this reason.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import create_engine, text
from sqlmodel import Session

from app.config import get_settings
from app.models import Job, JobStatus

logger = logging.getLogger("lawit.jobs")
settings = get_settings()

# A worker that dies mid-job leaves status='processing' forever. Anything
# held longer than this is assumed dead and returned to the queue.
STUCK_AFTER = timedelta(minutes=15)


def enqueue(
    session: Session, *, job_type: str, tenant_id: UUID | None, payload: dict[str, Any]
) -> Job:
    """Add a job to the caller's transaction.

    Enqueuing in the same transaction as the work it describes means a
    rolled-back upload cannot leave an orphan job pointing at a version
    row that was never committed.
    """
    job = Job(job_type=job_type, tenant_id=tenant_id, payload=payload)
    session.add(job)
    return job


def reap_stuck(session: Session) -> int:
    cutoff = datetime.now(UTC) - STUCK_AFTER
    result = session.execute(
        text("""
            UPDATE jobs SET status = 'pending', locked_at = NULL
             WHERE status = 'processing' AND locked_at < :cutoff
        """),
        {"cutoff": cutoff},
    )
    return result.rowcount or 0


def claim_one(session: Session) -> Job | None:
    """Take the next due job.

    SKIP LOCKED lets several workers poll the same table without blocking
    each other or handing the same job out twice.
    """
    row = session.execute(
        text("""
            UPDATE jobs SET status = 'processing', locked_at = now(), attempts = attempts + 1
             WHERE id = (
                SELECT id FROM jobs
                 WHERE status = 'pending' AND run_after <= now()
                 ORDER BY run_after
                 FOR UPDATE SKIP LOCKED
                 LIMIT 1
             )
         RETURNING id
        """)
    ).one_or_none()
    if row is None:
        return None
    return session.get(Job, row.id)


def _set_tenant(session: Session, tenant_id: UUID | None) -> None:
    """Bind the worker's transaction to the job's tenant.

    Same SET LOCAL discipline as a request. A job without a tenant is a
    platform-wide job and touches no tenant-scoped table.
    """
    if tenant_id is not None:
        session.execute(
            text("SELECT set_config('app.current_tenant', :t, true)"),
            {"t": str(tenant_id)},
        )


def run_one(session: Session, storage=None) -> bool:
    """Claim and run a single job. Returns False when the queue is empty."""
    from app.services import handlers

    job = claim_one(session)
    if job is None:
        return False

    try:
        _set_tenant(session, job.tenant_id)
        handlers.dispatch(session, job, storage=storage)
        job.status = JobStatus.completed
        job.last_error = None
    except Exception as exc:
        # Keep the reason: a job that fails with no recorded cause is a job
        # nobody can debug.
        job.last_error = f"{type(exc).__name__}: {exc}"[:2000]
        if job.attempts >= job.max_attempts:
            job.status = JobStatus.failed
            logger.error("job_exhausted id=%s type=%s", job.id, job.job_type)
        else:
            job.status = JobStatus.pending
            job.run_after = datetime.now(UTC) + timedelta(seconds=30 * job.attempts)
        logger.exception("job_failed id=%s type=%s", job.id, job.job_type)
    finally:
        job.locked_at = None
        session.add(job)
        session.commit()
    return True


def worker_engine():
    """Workers connect as the owner, not lawit_app.

    They legitimately operate across tenants, setting context per job, and
    they read `jobs`, which has no RLS.
    """
    return create_engine(settings.migration_database_url, pool_pre_ping=True)


def run_forever(poll_seconds: float = 2.0) -> None:  # pragma: no cover
    import time

    from app.storage import get_storage

    engine = worker_engine()
    storage = get_storage()
    logger.info("worker_started")
    while True:
        with Session(engine) as session:
            reap_stuck(session)
            session.commit()
            worked = run_one(session, storage=storage)
        if not worked:
            time.sleep(poll_seconds)
