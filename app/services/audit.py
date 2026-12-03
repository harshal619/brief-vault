"""Audit trail.

This is the justification for having no per-matter access control: everyone
in a firm can see everything, and every access is recorded. If these writes
stop happening, the flat access model stops being defensible.

Entries are written in the SAME transaction as the action they describe, so
an action can never exist without its audit row. Never call this with its
own session.
"""

from typing import Any
from uuid import UUID

from sqlmodel import Session

from app.models import AuditAction, AuditLog


def record(
    session: Session,
    *,
    tenant_id: UUID,
    user_id: UUID | None,
    action: AuditAction,
    entity_type: str,
    entity_id: UUID,
    **meta: Any,
) -> None:
    """Append one audit entry to the caller's open transaction.

    No commit here — the caller's transaction owns it. If the action rolls
    back, so does its audit entry, which is what we want: the log records
    what happened, not what was attempted.

    `meta` is structured context (section names, filenames, counts). Never
    put document text or extracted content in it.
    """
    session.add(
        AuditLog(
            tenant_id=tenant_id,
            user_id=user_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            meta=dict(meta),
        )
    )
