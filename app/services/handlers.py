"""Job handlers. One function per job_type."""

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlmodel import Session, select

from app.models import Document, DocumentVersion, Job
from app.services import extraction
from app.storage import Storage, get_storage

logger = logging.getLogger("lawit.jobs")

# Matches the ~30-day recovery window in architecture-decisions.md.
PURGE_AFTER = timedelta(days=30)


def extract_text(session: Session, job: Job, storage: Storage) -> None:
    """Pull the text layer out of an uploaded version.

    A scanned PDF ends as `not_searchable_scanned`, which is a successful
    outcome, not a failure — the file is stored and listed, it just is not
    searchable by content yet.
    """
    version_id = UUID(job.payload["document_version_id"])
    version = session.get(DocumentVersion, version_id)
    if version is None:
        # Upload rolled back after the job was enqueued, or the version was
        # purged. Nothing to do; not an error.
        logger.info("extract_text_skipped missing version_id=%s", version_id)
        return

    with storage.open(version.storage_key) as fh:
        status, text_content = extraction.extract(fh, version.mime_type)

    version.extraction_status = status
    version.extracted_text = text_content
    session.add(version)
    logger.info(
        "extract_text_done version_id=%s status=%s chars=%s",
        version_id, status.value, len(text_content or ""),
    )


def purge_deleted(session: Session, job: Job, storage: Storage) -> None:
    """Hard-delete documents past the recovery window.

    The only place bytes are actually destroyed, and never on a user
    request — a misclick must always be recoverable for 30 days.
    """
    cutoff = datetime.now(UTC) - PURGE_AFTER
    docs = session.exec(
        select(Document).where(
            Document.is_deleted.is_(True), Document.deleted_at < cutoff
        )
    ).all()
    for doc in docs:
        versions = session.exec(
            select(DocumentVersion).where(DocumentVersion.document_id == doc.id)
        ).all()
        for version in versions:
            storage.delete(version.storage_key)
            session.delete(version)
        # Drop the pointer before the rows it references.
        doc.current_version_id = None
        session.add(doc)
        session.flush()
        session.delete(doc)
    if docs:
        logger.info("purged_documents count=%s", len(docs))


_HANDLERS = {
    "extract_text": extract_text,
    "purge_deleted": purge_deleted,
}


def dispatch(session: Session, job: Job, storage: Storage | None = None) -> None:
    handler = _HANDLERS.get(job.job_type)
    if handler is None:
        raise ValueError(f"unknown job_type {job.job_type!r}")
    handler(session, job, storage or get_storage())
