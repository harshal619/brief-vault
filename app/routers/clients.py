"""Client endpoints. HTTP only — the logic is in app.services.clients."""

from typing import Annotated, Optional
from uuid import UUID

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field

from app.deps import CurrentUser, DbSession
from app.services import clients as service

router = APIRouter(prefix="/clients", tags=["clients"])

Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]


class ClientCreate(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    phone: Optional[str] = Field(default=None, max_length=32)
    email: Optional[str] = Field(default=None, max_length=320)
    address: Optional[str] = Field(default=None, max_length=1000)


class ClientRead(BaseModel):
    id: UUID
    name: str
    phone: Optional[str]
    email: Optional[str]
    address: Optional[str]


@router.get("", response_model=list[ClientRead])
def list_clients(
    session: DbSession, user: CurrentUser, limit: Limit = 50, offset: Offset = 0
):
    return service.list_clients(session, user, limit=limit, offset=offset)


@router.post("", response_model=ClientRead, status_code=status.HTTP_201_CREATED)
def create_client(body: ClientCreate, session: DbSession, user: CurrentUser):
    return service.create_client(session, user, **body.model_dump())


@router.get("/{client_id}", response_model=ClientRead)
def get_client(client_id: UUID, session: DbSession, user: CurrentUser):
    return service.get_client(session, user, client_id)
