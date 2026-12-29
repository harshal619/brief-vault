"""Document endpoints. HTTP only — logic is in app.services.documents."""

from datetime import datetime
from typing import Annotated, Optional
from uuid import UUID

from fastapi import APIRouter, File, Form, Query, Response, UploadFile, status
from fastapi.responses import RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.deps import CurrentUser, DbSession, StorageDep
from app.models import ExtractionStatus
from app.services import documents as service
from app.services import search as search_service
from app.storage import LocalStorage, verify_local_token

router = APIRouter(prefix="/documents", tags=["documents"])

Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]


class DocumentRead(BaseModel):
    id: UUID
    matter_id: UUID
    section_name: str
    file_name: str
    current_version_id: Optional[UUID]
    created_at: Optional[datetime]

    # Joined from the current version so a list of 200 rows is one query.
    version_number: Optional[int] = None
    size_bytes: Optional[int] = None
    mime_type: Optional[str] = None
    # The list shows this only when it is NOT `indexed`: saying
    # "searchable" on nine rows in ten is noise, and the exceptional case
    # is the one that explains why a search found nothing.
    extraction_status: Optional[ExtractionStatus] = None


class VersionRead(BaseModel):
    id: UUID
    version_number: int
    mime_type: str
    size_bytes: int
    checksum: Optional[str]
    extraction_status: ExtractionStatus
    uploaded_at: Optional[datetime]


class DownloadResponse(BaseModel):
    url: str


class SearchHit(BaseModel):
    id: UUID
    matter_id: UUID
    file_name: str
    section_name: str
    matched: str
    score: float


@router.post("", response_model=DocumentRead, status_code=status.HTTP_201_CREATED)
def upload_document(
    session: DbSession,
    user: CurrentUser,
    storage: StorageDep,
    matter_id: Annotated[UUID, Form()],
    section_name: Annotated[str, Form(max_length=200)],
    file: Annotated[UploadFile, File()],
    # Supplying this adds a new VERSION of an existing document rather
    # than creating a second one. Re-upload never overwrites.
    document_id: Annotated[Optional[UUID], Form()] = None,
):
    document, _ = service.upload(
        session,
        user,
        storage,
        matter_id=matter_id,
        section_name=section_name,
        file_name=file.filename or "untitled",
        mime_type=file.content_type or "application/octet-stream",
        fileobj=file.file,
        document_id=document_id,
    )
    return document


@router.get("", response_model=list[DocumentRead])
def list_documents(
    session: DbSession,
    user: CurrentUser,
    matter_id: UUID,
    section_name: Optional[str] = Query(default=None, max_length=200),
    limit: Limit = 50,
    offset: Offset = 0,
):
    rows = service.list_with_versions(
        session, user, matter_id, section_name=section_name, limit=limit, offset=offset
    )
    return [
        DocumentRead(
            **doc.model_dump(),
            version_number=ver.version_number if ver else None,
            size_bytes=ver.size_bytes if ver else None,
            mime_type=ver.mime_type if ver else None,
            extraction_status=ver.extraction_status if ver else None,
        )
        for doc, ver in rows
    ]


@router.get("/search", response_model=list[SearchHit])
def search(
    session: DbSession,
    user: CurrentUser,
    q: str = Query(min_length=2, max_length=200),
    matter_id: Optional[UUID] = None,
    limit: Limit = 25,
):
    return search_service.search_documents(
        session, query=q, matter_id=matter_id, limit=limit
    )


@router.get("/content/{token}", include_in_schema=False)
def local_content(token: str, storage: StorageDep):
    """Serves bytes for the LocalStorage backend only.

    S3 presigned URLs go straight to S3 and never reach this route. The
    token is signed and short-lived, so this is the same permission model,
    not a dev-only bypass.
    """
    if not isinstance(storage, LocalStorage):
        return Response(status_code=404)
    try:
        key, filename, inline = verify_local_token(token)
    except Exception:
        return Response(status_code=403)
    import mimetypes

    guessed, _ = mimetypes.guess_type(filename)
    return StreamingResponse(
        storage.open(key),
        # An inline render needs the real type; a download does not, and a
        # generic one stops a browser executing anything it is handed.
        media_type=(guessed or "application/octet-stream") if inline else "application/octet-stream",
        headers={
            "content-disposition": f'{"inline" if inline else "attachment"}; filename="{filename}"',
            # The bytes are a third party's. Without this a file served
            # as text could be sniffed into HTML and run as a page.
            # NOTE: this covers LocalStorage only. S3 serves a presigned
            # GET and there is no Response* override for this header, so
            # on S3 the protection has to come from the object's own
            # metadata at upload time — tracked as a gap.
            "x-content-type-options": "nosniff",
        },
    )


@router.get("/{document_id}", response_model=DocumentRead)
def get_document(document_id: UUID, session: DbSession, user: CurrentUser):
    return service.get_document(session, user, document_id)


@router.get("/{document_id}/versions", response_model=list[VersionRead])
def list_versions(document_id: UUID, session: DbSession, user: CurrentUser):
    return service.list_versions(session, user, document_id)


@router.get("/{document_id}/download", response_model=DownloadResponse)
def download(
    document_id: UUID,
    session: DbSession,
    user: CurrentUser,
    storage: StorageDep,
    version: Optional[int] = Query(default=None, ge=1),
    redirect: bool = False,
    inline: bool = False,
):
    """Mint a short-lived presigned URL after the permission check.

    Returns the URL as JSON by default so a frontend can decide what to do
    with it; `?redirect=true` issues a 307 for direct browser use.
    """
    url = service.download_url(
        session, user, storage, document_id, version_number=version, inline=inline
    )
    if redirect:
        return RedirectResponse(url, status_code=status.HTTP_307_TEMPORARY_REDIRECT)
    return DownloadResponse(url=url)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(document_id: UUID, session: DbSession, user: CurrentUser):
    """Soft delete. The row and the S3 object both survive the ~30-day
    recovery window; a background job purges them afterwards."""
    service.soft_delete(session, user, document_id)


@router.post("/{document_id}/restore", response_model=DocumentRead)
def restore_document(document_id: UUID, session: DbSession, user: CurrentUser):
    return service.restore(session, user, document_id)
