"""Document business logic: upload, versioning, retrieval, soft delete."""

import hashlib
from datetime import UTC, datetime
from typing import BinaryIO
from uuid import UUID

from sqlalchemy import text
from sqlmodel import Session, select

from app.exceptions import DocumentNotFound, MatterNotFound
from app.models import (
    AuditAction,
    Document,
    DocumentVersion,
    ExtractionStatus,
    Matter,
    User,
)
from app.services import audit, jobs
from app.services.roles import require_admin
from app.storage import Storage, build_storage_key


def _checksum_and_size(fileobj: BinaryIO) -> tuple[str, int]:
    """SHA-256 and byte count, streamed so a 20MB file never lands in
    memory whole. Leaves the handle rewound for the caller."""
    digest = hashlib.sha256()
    size = 0
    for chunk in iter(lambda: fileobj.read(1024 * 1024), b""):
        digest.update(chunk)
        size += len(chunk)
    fileobj.seek(0)
    return digest.hexdigest(), size


def _next_version_number(session: Session, document_id: UUID) -> int:
    """max + 1, under a lock on the parent document.

    The lock is the point. Without it two concurrent uploads both read the
    same max, both compute the same number, and one dies on the unique
    constraint. Locking the parent row serialises them instead.
    """
    session.execute(
        text("SELECT id FROM documents WHERE id = :id FOR UPDATE"), {"id": document_id}
    )
    current = session.exec(
        select(DocumentVersion.version_number)
        .where(DocumentVersion.document_id == document_id)
        .order_by(DocumentVersion.version_number.desc())
        .limit(1)
    ).first()
    return (current or 0) + 1


def _require_matter(session: Session, matter_id: UUID) -> Matter:
    matter = session.exec(select(Matter).where(Matter.id == matter_id)).first()
    if matter is None:
        raise MatterNotFound
    return matter


def get_document(session: Session, user: User, document_id: UUID) -> Document:
    doc = session.exec(
        select(Document).where(
            Document.id == document_id, Document.is_deleted.is_(False)
        )
    ).first()
    if doc is None:
        # Another tenant's document, a deleted one, and a nonexistent one
        # are all indistinguishable from outside. That is intentional.
        raise DocumentNotFound
    return doc


def list_documents(
    session: Session,
    user: User,
    matter_id: UUID,
    *,
    section_name: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Document]:
    _require_matter(session, matter_id)
    stmt = select(Document).where(
        Document.matter_id == matter_id, Document.is_deleted.is_(False)
    )
    if section_name:
        stmt = stmt.where(Document.section_name == section_name)
    stmt = stmt.order_by(Document.created_at.desc()).limit(limit).offset(offset)
    return list(session.exec(stmt).all())


def list_with_versions(
    session: Session,
    user: User,
    matter_id: UUID,
    *,
    section_name: str | None = None,
    limit: int = 200,
    offset: int = 0,
) -> list[tuple[Document, DocumentVersion | None]]:
    """Documents plus their current version, in one query.

    The list shows version number, size and whether the text was
    extractable; fetching that per row would be an N+1 against a table
    that is already the largest in the database.
    """
    _require_matter(session, matter_id)
    stmt = (
        select(Document, DocumentVersion)
        .outerjoin(DocumentVersion, Document.current_version_id == DocumentVersion.id)
        .where(Document.matter_id == matter_id, Document.is_deleted.is_(False))
    )
    if section_name:
        stmt = stmt.where(Document.section_name == section_name)
    stmt = stmt.order_by(Document.created_at.desc()).limit(limit).offset(offset)
    return list(session.exec(stmt).all())


def upload(
    session: Session,
    user: User,
    storage: Storage,
    *,
    matter_id: UUID,
    section_name: str,
    file_name: str,
    mime_type: str,
    fileobj: BinaryIO,
    document_id: UUID | None = None,
) -> tuple[Document, DocumentVersion]:
    """Store a file as a new document, or as a new version of one.

    Re-upload NEVER overwrites: it adds a `document_versions` row with its
    own storage key, so history is intact and no object is ever replaced.
    """
    matter = _require_matter(session, matter_id)

    if document_id is None:
        document = Document(
            tenant_id=user.tenant_id,
            matter_id=matter_id,
            section_name=section_name,
            file_name=file_name,
            created_by=user.id,
        )
        session.add(document)
        session.flush()
        version_number = 1
    else:
        document = get_document(session, user, document_id)
        version_number = _next_version_number(session, document.id)

    checksum, size = _checksum_and_size(fileobj)
    key = build_storage_key(
        tenant_id=user.tenant_id,
        matter_id=matter_id,
        document_id=document.id,
        version=version_number,
        filename=file_name,
    )

    # Bytes first. A stored object with no row is recoverable garbage; a
    # row pointing at an object that was never written is a broken
    # document the user can see and cannot open.
    storage.put(key, fileobj, mime_type)

    version = DocumentVersion(
        tenant_id=user.tenant_id,
        document_id=document.id,
        version_number=version_number,
        storage_key=key,
        mime_type=mime_type,
        size_bytes=size,
        checksum=checksum,
        extraction_status=ExtractionStatus.pending,
        uploaded_by=user.id,
    )
    session.add(version)
    session.flush()

    document.current_version_id = version.id
    session.add(document)

    # Extraction is a background job: a large PDF takes seconds to parse
    # and the upload must not wait on it.
    jobs.enqueue(
        session,
        job_type="extract_text",
        tenant_id=user.tenant_id,
        payload={"document_version_id": str(version.id)},
    )
    audit.record(
        session,
        tenant_id=user.tenant_id,
        user_id=user.id,
        action=AuditAction.create,
        entity_type="document",
        entity_id=document.id,
        file_name=file_name,
        version=version_number,
        size_bytes=size,
    )
    session.flush()
    return document, version


def download_url(
    session: Session, user: User, storage: Storage, document_id: UUID,
    *, version_number: int | None = None, inline: bool = False,
) -> str:
    """A short-lived presigned URL, issued only after this check.

    The audit entry is written here, when the URL is minted — which is the
    honest moment, since a presigned URL can be used (or shared) later
    without touching us again. Keep the TTL short for that reason.
    """
    document = get_document(session, user, document_id)
    stmt = select(DocumentVersion).where(DocumentVersion.document_id == document.id)
    if version_number is not None:
        stmt = stmt.where(DocumentVersion.version_number == version_number)
    else:
        stmt = stmt.order_by(DocumentVersion.version_number.desc())
    version = session.exec(stmt.limit(1)).first()
    if version is None:
        raise DocumentNotFound

    audit.record(
        session,
        tenant_id=user.tenant_id,
        user_id=user.id,
        action=AuditAction.download,
        entity_type="document",
        entity_id=document.id,
        version=version.version_number,
    )
    return storage.presigned_url(
        version.storage_key, filename=document.file_name, inline=inline
    )


def list_versions(session: Session, user: User, document_id: UUID) -> list[DocumentVersion]:
    document = get_document(session, user, document_id)
    return list(
        session.exec(
            select(DocumentVersion)
            .where(DocumentVersion.document_id == document.id)
            .order_by(DocumentVersion.version_number.desc())
        ).all()
    )


def soft_delete(session: Session, user: User, document_id: UUID) -> None:
    """Mark deleted and keep everything.

    Admin only. Reads stay flat across the firm, but destroying something
    is a write, and restricting a write is not the same as hiding a row —
    see the access-control note in the architecture doc.

    Row and S3 object both stay for the ~30-day recovery window; a
    background purge job removes them afterwards. Nothing is destroyed on
    a user request.
    """
    require_admin(user)
    document = get_document(session, user, document_id)
    document.is_deleted = True
    document.deleted_at = datetime.now(UTC)
    session.add(document)
    audit.record(
        session,
        tenant_id=user.tenant_id,
        user_id=user.id,
        action=AuditAction.delete,
        entity_type="document",
        entity_id=document.id,
        file_name=document.file_name,
    )


def restore(session: Session, user: User, document_id: UUID) -> Document:
    """Undo a soft delete inside the recovery window."""
    document = session.exec(
        select(Document).where(
            Document.id == document_id, Document.is_deleted.is_(True)
        )
    ).first()
    if document is None:
        raise DocumentNotFound
    document.is_deleted = False
    document.deleted_at = None
    session.add(document)
    audit.record(
        session,
        tenant_id=user.tenant_id,
        user_id=user.id,
        action=AuditAction.update,
        entity_type="document",
        entity_id=document.id,
        restored=True,
    )
    session.flush()
    return document
