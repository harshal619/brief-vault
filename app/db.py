"""Database engine and tenant-scoped sessions.

This module is the single place tenant context is established. Everything
else in the app receives an already-scoped Session and must never open its
own connection — see the non-negotiable rules in CLAUDE.md.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import text
from sqlmodel import Session, create_engine

from app.config import get_settings

settings = get_settings()

engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    # Connections are pooled and reused across tenants. That is exactly why
    # tenant context must be set with SET LOCAL inside each transaction.
    connect_args={"options": f"-c timezone={settings.db_timezone}"},
)


def _set_tenant(session: Session, tenant_id: UUID) -> None:
    """Bind this transaction to one tenant.

    set_config(..., is_local => true) IS `SET LOCAL`, with one critical
    advantage: it accepts a bound parameter. `SET LOCAL app.current_tenant
    = '<uuid>'` cannot be parameterised, so writing it would mean
    interpolating a value into SQL. Never do that here.

    The setting lasts until the transaction ends. Afterwards the GUC reads
    back as an empty string, which is why every policy wraps it in NULLIF.
    """
    session.execute(
        text("SELECT set_config('app.current_tenant', :tenant_id, true)"),
        {"tenant_id": str(tenant_id)},
    )


@contextmanager
def tenant_session(tenant_id: UUID) -> Iterator[Session]:
    """A Session whose every statement is scoped to one tenant.

    The first statement opens the transaction that SET LOCAL applies to, so
    the tenant binding and the caller's queries are guaranteed to share it.
    """
    with Session(engine) as session:
        _set_tenant(session, tenant_id)
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise


@contextmanager
def unscoped_session() -> Iterator[Session]:
    """A Session with NO tenant context.

    Only for the login path, which cannot know the tenant yet. Every
    tenant-scoped table returns zero rows through this session — the
    policies see NULL and match nothing. The sole way to read anything is
    auth_lookup_user(), which is SECURITY DEFINER. Do not add a second use
    without reading the RLS notes in the architecture doc.
    """
    with Session(engine) as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
