"""Invitations. HTTP only — the logic is in app.services.invitations.

Two halves with different authentication, which is the whole point:
creating, listing and revoking are admin actions on an open session;
previewing and accepting are done by somebody who has no account yet and
therefore no session at all.
"""

from datetime import datetime
from typing import Annotated, Optional
from uuid import UUID

from fastapi import APIRouter, Query, status
from pydantic import BaseModel, EmailStr, Field

from app.db import unscoped_session
from app.deps import CurrentUser, DbSession
from app.models import UserRole
from app.services import invitations as service

router = APIRouter(prefix="/invitations", tags=["invitations"])

Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]


class InviteRequest(BaseModel):
    email: EmailStr = Field(max_length=320)
    # Defaults to attorney, not admin: handing out administration should
    # be a deliberate choice, never what happens when a field is left out.
    role: UserRole = UserRole.attorney


class InvitationRead(BaseModel):
    id: UUID
    email: EmailStr
    role: str
    expires_at: datetime
    created_at: Optional[datetime]


class InviteCreated(BaseModel):
    invitation: InvitationRead
    # Shown to the admin once and never stored. The frontend builds the
    # link from it against its own origin, so no deployment URL has to be
    # configured on the backend.
    token: str


class PreviewResponse(BaseModel):
    firm_name: str
    email: EmailStr
    role: str


class AcceptRequest(BaseModel):
    token: str = Field(max_length=2000)
    full_name: str = Field(min_length=1, max_length=200)
    # No min_length here — the policy lives in validate_password, so one
    # rule covers registration and this path identically.
    password: str = Field(max_length=72)


class AcceptResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


def _read(inv) -> InvitationRead:
    return InvitationRead(
        id=inv.id,
        email=inv.email,
        role=inv.role.value,
        expires_at=inv.expires_at,
        created_at=inv.created_at,
    )


# ---------------------------------------------------------------------
# Unauthenticated: the invitee has no account yet.
#
# Declared before the /{invitation_id} route so the literal path always
# wins — a colleague's invitation id can never be read as "accept".
# ---------------------------------------------------------------------


@router.get("/accept", response_model=PreviewResponse)
def preview_invitation(token: str = Query(max_length=2000)):
    """What firm, what address, what role — before anyone types anything."""
    with unscoped_session() as session:
        return PreviewResponse(**service.preview(session, token))


@router.post("/accept", response_model=AcceptResponse, status_code=status.HTTP_201_CREATED)
def accept_invitation(body: AcceptRequest):
    with unscoped_session() as session:
        _, token = service.accept(
            session, body.token, full_name=body.full_name, password=body.password
        )
    return AcceptResponse(access_token=token)


# ---------------------------------------------------------------------
# Admin only.
# ---------------------------------------------------------------------


@router.post("", response_model=InviteCreated, status_code=status.HTTP_201_CREATED)
def invite(body: InviteRequest, session: DbSession, user: CurrentUser):
    invitation, token = service.create(session, user, email=body.email, role=body.role)
    return InviteCreated(invitation=_read(invitation), token=token)


@router.get("", response_model=list[InvitationRead])
def list_invitations(
    session: DbSession, user: CurrentUser, limit: Limit = 50, offset: Offset = 0
):
    pending = service.list_pending(session, user)
    return [_read(i) for i in pending[offset : offset + limit]]


@router.delete("/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_invitation(invitation_id: UUID, session: DbSession, user: CurrentUser):
    service.revoke(session, user, invitation_id)
