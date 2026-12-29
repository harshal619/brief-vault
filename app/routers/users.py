"""The people in a firm.

Listing colleagues is not role-gated. Reads are flat inside a tenant by
design — there is no per-matter access control, and accountability comes
from the audit log rather than from hiding who else is here. Changing
anybody, including inviting, is a different matter and lives behind the
admin gate in the invitations service.
"""

from datetime import datetime
from typing import Annotated, Optional
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, EmailStr
from sqlmodel import select

from app.deps import CurrentUser, DbSession
from app.models import User

router = APIRouter(prefix="/users", tags=["users"])

Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]


class UserRead(BaseModel):
    """Never the table model: that would leak hashed_password, tenant_id
    and every column added later."""

    id: UUID
    email: EmailStr
    full_name: str
    role: str
    is_active: bool
    created_at: Optional[datetime]


@router.get("", response_model=list[UserRead])
def list_users(
    session: DbSession, user: CurrentUser, limit: Limit = 50, offset: Offset = 0
):
    # RLS scopes this to the caller's firm; there is no tenant_id predicate
    # here and there must not be one.
    rows = session.exec(
        select(User).order_by(User.created_at).limit(limit).offset(offset)  # type: ignore[arg-type]
    ).all()
    return [
        UserRead(
            id=u.id,
            email=u.email,
            full_name=u.full_name,
            role=u.role.value,
            is_active=u.is_active,
            created_at=u.created_at,
        )
        for u in rows
    ]
