"""Matter business logic.

Imports no fastapi. Raises domain exceptions, which main.py maps to HTTP.
"""

from uuid import UUID

from psycopg import errors as pg_errors
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.constants import sections_for
from app.exceptions import DuplicateMatterNumber, MatterNotFound, UnknownClient
from app.models import AuditAction, Document, Matter, User
from app.services import audit


def _visible(user: User):
    """The matters this user may see.

    Today: everything in the firm. RLS already restricts rows to the
    tenant, so this adds no filter — it exists so a future per-matter rule
    has exactly one home. Every read below goes through it.
    """
    return select(Matter)


def list_matters(
    session: Session, user: User, *, limit: int = 50, offset: int = 0
) -> list[Matter]:
    stmt = _visible(user).order_by(Matter.created_at.desc()).limit(limit).offset(offset)
    return list(session.exec(stmt).all())


def get_matter(session: Session, user: User, matter_id: UUID, *, audit_view: bool = True) -> Matter:
    matter = session.exec(_visible(user).where(Matter.id == matter_id)).first()
    if matter is None:
        raise MatterNotFound
    if audit_view:
        audit.record(
            session,
            tenant_id=user.tenant_id,
            user_id=user.id,
            action=AuditAction.view,
            entity_type="matter",
            entity_id=matter.id,
            matter_number=matter.matter_number,
        )
    return matter


def create_matter(session: Session, user: User, **fields) -> Matter:
    matter = Matter(tenant_id=user.tenant_id, **fields)
    session.add(matter)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        if isinstance(exc.orig, pg_errors.UniqueViolation):
            # Brief No. is typed in by the user, so a collision is ordinary
            # form validation, never a 500.
            raise DuplicateMatterNumber(fields.get("matter_number", "")) from exc
        if isinstance(exc.orig, pg_errors.ForeignKeyViolation):
            # Includes pointing at another tenant's client: the composite FK
            # on (tenant_id, client_id) refuses it.
            raise UnknownClient from exc
        raise

    audit.record(
        session,
        tenant_id=user.tenant_id,
        user_id=user.id,
        action=AuditAction.create,
        entity_type="matter",
        entity_id=matter.id,
        matter_number=matter.matter_number,
    )
    session.refresh(matter)
    return matter


def sections_for_matter(session: Session, user: User, matter_id: UUID) -> list[str]:
    """Section tabs for a matter: the curated defaults for its type, plus
    any custom categories already used on it."""
    matter = get_matter(session, user, matter_id, audit_view=False)
    used = session.exec(
        select(Document.section_name)
        .where(Document.matter_id == matter_id, Document.is_deleted.is_(False))
        .distinct()
    ).all()
    return sections_for(matter.matter_type, used=list(used))
