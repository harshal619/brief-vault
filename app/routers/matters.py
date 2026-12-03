"""Matter endpoints. HTTP only — the logic is in app.services.matters."""

from datetime import date
from typing import Annotated, Optional
from uuid import UUID

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field

from app.deps import CurrentUser, DbSession
from app.models import MatterStatus, MatterType
from app.services import matters as service

router = APIRouter(prefix="/matters", tags=["matters"])

Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]


class MatterCreate(BaseModel):
    client_id: UUID
    # "Brief No." — opaque and user-supplied, so bounded rather than typed.
    matter_number: str = Field(min_length=1, max_length=64)
    short_title: str = Field(min_length=1, max_length=500)
    matter_type: MatterType = MatterType.non_litigation
    cnr: Optional[str] = Field(default=None, max_length=64)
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
def list_matters(
    session: DbSession, user: CurrentUser, limit: Limit = 50, offset: Offset = 0
):
    return service.list_matters(session, user, limit=limit, offset=offset)


@router.post("", response_model=MatterRead, status_code=status.HTTP_201_CREATED)
def create_matter(body: MatterCreate, session: DbSession, user: CurrentUser):
    return service.create_matter(session, user, **body.model_dump(exclude_none=True))


@router.get("/{matter_id}", response_model=MatterRead)
def get_matter(matter_id: UUID, session: DbSession, user: CurrentUser):
    return service.get_matter(session, user, matter_id)


@router.get("/{matter_id}/sections", response_model=list[str])
def list_sections(matter_id: UUID, session: DbSession, user: CurrentUser):
    return service.sections_for_matter(session, user, matter_id)
