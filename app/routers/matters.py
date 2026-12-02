"""Matters ("Briefs").

Every listing goes through `visible_matters()`. There is no per-matter
access control in v1 — everyone in a firm sees every matter — but routing
all reads through one place means a filter can be introduced here alone if
that ever changes. Do not hand-roll `select(Matter)` in a new endpoint.
"""

from datetime import date
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from psycopg import errors as pg_errors
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.constants import sections_for
from app.deps import CurrentUser, DbSession
from app.models import Document, Matter, MatterStatus, MatterType, User

router = APIRouter(prefix="/matters", tags=["matters"])


def visible_matters(session: Session, user: User):
    """The matters this user may see.

    Today: everything in the firm. RLS already restricts rows to the
    tenant, so this adds no filter — it exists so that a future
    per-matter rule has exactly one home.
    """
    return select(Matter)


class MatterCreate(BaseModel):
    client_id: UUID
    matter_number: str
    short_title: str
    matter_type: MatterType = MatterType.non_litigation
    cnr: Optional[str] = None
    opened_date: Optional[date] = None


class MatterRead(BaseModel):
    id: UUID
    client_id: UUID
    matter_number: str
    short_title: str
    matter_type: MatterType
    status: MatterStatus
    cnr: Optional[str]
    opened_date: Optional[date]


@router.get("", response_model=list[MatterRead])
def list_matters(session: DbSession, user: CurrentUser) -> list[Matter]:
    return list(session.exec(visible_matters(session, user)).all())


@router.post("", response_model=MatterRead, status_code=status.HTTP_201_CREATED)
def create_matter(body: MatterCreate, session: DbSession, user: CurrentUser) -> Matter:
    matter = Matter(tenant_id=user.tenant_id, **body.model_dump(exclude_none=True))
    session.add(matter)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        # Brief No. is typed in by the user, so a collision is an ordinary
        # validation failure on the form — never a 500.
        if isinstance(exc.orig, pg_errors.UniqueViolation):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"Brief No. {body.matter_number!r} is already in use",
            ) from exc
        if isinstance(exc.orig, pg_errors.ForeignKeyViolation):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown client") from exc
        raise
    session.refresh(matter)
    return matter


@router.get("/{matter_id}", response_model=MatterRead)
def get_matter(matter_id: UUID, session: DbSession, user: CurrentUser) -> Matter:
    matter = session.exec(
        visible_matters(session, user).where(Matter.id == matter_id)
    ).first()
    if matter is None:
        # Also the path for another tenant's matter: RLS makes it invisible,
        # so it is indistinguishable from one that does not exist.
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Matter not found")
    return matter


@router.get("/{matter_id}/sections", response_model=list[str])
def list_sections(matter_id: UUID, session: DbSession, user: CurrentUser) -> list[str]:
    """The section tabs this matter offers.

    The curated default list for its type, plus any custom section names
    already used on it, so a category a lawyer typed in never vanishes.
    """
    matter = get_matter(matter_id, session, user)
    used = session.exec(
        select(Document.section_name)
        .where(Document.matter_id == matter_id, Document.is_deleted == False)  # noqa: E712
        .distinct()
    ).all()
    return sections_for(matter.matter_type, used=list(used))
