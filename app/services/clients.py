"""Client business logic."""

from uuid import UUID

from sqlmodel import Session, select

from app.exceptions import ClientNotFound
from app.models import AuditAction, Client, User
from app.services import audit


def list_clients(
    session: Session, user: User, *, limit: int = 50, offset: int = 0
) -> list[Client]:
    stmt = select(Client).order_by(Client.name).limit(limit).offset(offset)
    return list(session.exec(stmt).all())


def get_client(session: Session, user: User, client_id: UUID) -> Client:
    client = session.exec(select(Client).where(Client.id == client_id)).first()
    if client is None:
        # Another tenant's client lands here too — RLS hides it, so it is
        # indistinguishable from one that does not exist.
        raise ClientNotFound
    return client


def create_client(session: Session, user: User, **fields) -> Client:
    # tenant_id comes from the signed token, never the request body. The
    # RLS WITH CHECK would refuse a mismatch anyway.
    client = Client(tenant_id=user.tenant_id, **fields)
    session.add(client)
    session.flush()
    audit.record(
        session,
        tenant_id=user.tenant_id,
        user_id=user.id,
        action=AuditAction.create,
        entity_type="client",
        entity_id=client.id,
        name=client.name,
    )
    session.refresh(client)
    return client
