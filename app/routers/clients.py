"""Clients. The top of the Client -> Matter -> Document hierarchy."""

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel
from sqlmodel import select

from app.deps import CurrentUser, DbSession
from app.models import Client

router = APIRouter(prefix="/clients", tags=["clients"])


class ClientCreate(BaseModel):
    name: str
    phone: Optional[str] = None
    email: Optional[str] = None
    address: Optional[str] = None


class ClientRead(BaseModel):
    id: UUID
    name: str
    phone: Optional[str]
    email: Optional[str]
    address: Optional[str]


@router.get("", response_model=list[ClientRead])
def list_clients(session: DbSession, user: CurrentUser) -> list[Client]:
    return list(session.exec(select(Client).order_by(Client.name)).all())


@router.post("", response_model=ClientRead, status_code=status.HTTP_201_CREATED)
def create_client(body: ClientCreate, session: DbSession, user: CurrentUser) -> Client:
    # tenant_id comes from the signed token, never from the request body.
    # The RLS WITH CHECK would reject a mismatch anyway, but the value
    # should never be client-supplied in the first place.
    client = Client(tenant_id=user.tenant_id, **body.model_dump())
    session.add(client)
    session.flush()
    session.refresh(client)
    return client


@router.get("/{client_id}", response_model=ClientRead)
def get_client(client_id: UUID, session: DbSession, user: CurrentUser) -> Client:
    client = session.exec(select(Client).where(Client.id == client_id)).first()
    if client is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Client not found")
    return client
