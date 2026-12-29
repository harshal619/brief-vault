"""Inviting a colleague into a firm, and accepting.

The hard part is accepting. The person holding the link has no session,
so there is no tenant context — and `invitations` is RLS-scoped like
every other tenant table. The obvious fix is a second SECURITY DEFINER
function, and the rules forbid that for good reason: each one is a door
around the only mechanism we trust.

So the link carries a JWT *we* signed, holding the tenant id and the
invitation's id. Verifying our own signature turns an untrusted URL into
a tenant id we are entitled to believe, the transaction adopts it with
set_config, and reading the invitation is then an ordinary scoped read
that the policy approves on its own terms. Same ordering trick as
registration, no bypass, no new door.

This is NOT a licence to take tenant_id from a request. The rule is that
it comes from a token we signed, and an invitation token is exactly that.
A tenant id read out of a body or a query string is still forbidden.
"""

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.exceptions import (
    AlreadyInFirm,
    EmailAlreadyRegistered,
    InvitationNotUsable,
    NotFound,
)
from app.models import AuditAction, Invitation, Tenant, User, UserRole
from app.security import (
    create_access_token,
    create_invite_token,
    decode_invite_token,
    hash_password,
)
from app.services import audit
from app.services.onboarding import validate_password
from app.services.roles import require_admin

logger = logging.getLogger("lawit.invitations")

# A week. Long enough to survive a holiday, short enough that a link
# forwarded into a mail thread does not stay live for a year.
INVITE_TTL_DAYS = 7


def create(
    session: Session, user: User, *, email: str, role: UserRole
) -> tuple[Invitation, str]:
    """Invite somebody. Returns the row and the one-time token.

    The token is returned here and never stored, so it is shown to the
    admin once. Losing it means revoking and inviting again, which is the
    right trade: a token we could re-display is a token sitting in the
    database waiting to be read.
    """
    require_admin(user)

    # Within the firm we can say plainly that the address is already here —
    # it is their own colleague, not a disclosure about another firm.
    existing = session.exec(select(User).where(User.email == email)).first()
    if existing is not None:
        raise AlreadyInFirm

    invitation = Invitation(
        tenant_id=user.tenant_id,
        email=email,
        role=role,
        invited_by=user.id,
        expires_at=datetime.now(UTC) + timedelta(days=INVITE_TTL_DAYS),
    )
    session.add(invitation)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        # The partial unique index: one live invitation per address.
        raise AlreadyInFirm("That address already has an invitation pending") from exc

    audit.record(
        session,
        tenant_id=user.tenant_id,
        user_id=user.id,
        action=AuditAction.create,
        entity_type="invitation",
        entity_id=invitation.id,
        email=email,
        role=role.value,
    )
    token = create_invite_token(invitation.id, user.tenant_id, INVITE_TTL_DAYS)
    logger.info("invitation_created tenant_id=%s role=%s", user.tenant_id, role.value)
    return invitation, token


def list_pending(session: Session, user: User) -> list[Invitation]:
    require_admin(user)
    return list(
        session.exec(
            select(Invitation)
            .where(Invitation.accepted_at.is_(None))  # type: ignore[union-attr]
            .where(Invitation.revoked_at.is_(None))  # type: ignore[union-attr]
            .order_by(Invitation.created_at.desc())  # type: ignore[attr-defined]
        ).all()
    )


def revoke(session: Session, user: User, invitation_id: UUID) -> None:
    """Kill a live link. The only remedy if one is sent to the wrong address."""
    require_admin(user)
    invitation = session.exec(
        select(Invitation).where(Invitation.id == invitation_id)
    ).first()
    # Another firm's invitation is simply not found — same reasoning as a
    # brief: a 403 would confirm it exists.
    if invitation is None:
        raise NotFound
    if invitation.accepted_at is not None:
        raise InvitationNotUsable("That invitation has already been accepted")
    invitation.revoked_at = datetime.now(UTC)
    session.add(invitation)
    audit.record(
        session,
        tenant_id=user.tenant_id,
        user_id=user.id,
        action=AuditAction.delete,
        entity_type="invitation",
        entity_id=invitation.id,
    )


def _adopt(session: Session, token: str) -> Invitation:
    """Verify the token, adopt its tenant, and load the invitation.

    Every reason to refuse is folded into one exception type. The caller
    holds the link, so the message says which it was.
    """
    try:
        payload = decode_invite_token(token)
        tenant_id = UUID(payload["tid"])
        invitation_id = UUID(payload["inv"])
    except jwt.ExpiredSignatureError as exc:
        raise InvitationNotUsable("This invitation has expired") from exc
    except (jwt.InvalidTokenError, KeyError, ValueError) as exc:
        # A bad signature, the wrong token type, or a mangled link. Never
        # echo the underlying error: it would distinguish a forged
        # signature from a malformed one.
        raise InvitationNotUsable("This invitation link is not valid") from exc

    # The signature is ours, so this id is trustworthy. Everything below
    # is an ordinary tenant-scoped read.
    session.execute(
        text("SELECT set_config('app.current_tenant', :t, true)"), {"t": str(tenant_id)}
    )

    invitation = session.exec(
        # FOR UPDATE: two people opening the same link at once must not
        # both get through to the user insert. The loser then sees
        # "already accepted" rather than a unique-violation 500.
        select(Invitation).where(Invitation.id == invitation_id).with_for_update()
    ).first()
    if invitation is None:
        raise InvitationNotUsable("This invitation link is not valid")
    if invitation.revoked_at is not None:
        raise InvitationNotUsable("This invitation has been withdrawn")
    if invitation.accepted_at is not None:
        raise InvitationNotUsable("This invitation has already been used")
    # The column, not just the token's exp — the database has its own say.
    if invitation.expires_at < datetime.now(UTC):
        raise InvitationNotUsable("This invitation has expired")
    return invitation


def preview(session: Session, token: str) -> dict:
    """What the accept screen shows before anyone types anything.

    Writes nothing, and reveals only what the holder of the link is
    already entitled to know: which firm, which address, which role.
    """
    invitation = _adopt(session, token)
    tenant = session.get(Tenant, invitation.tenant_id)
    return {
        "firm_name": tenant.name if tenant else "",
        "email": invitation.email,
        "role": invitation.role.value,
    }


def accept(
    session: Session, token: str, *, full_name: str, password: str
) -> tuple[User, str]:
    """Redeem an invitation. Returns the new user and an access token.

    The invitee chooses their own password — the admin never sets one and
    so never knows it.
    """
    invitation = _adopt(session, token)
    # After _adopt, so a bad link fails before we spend anything on it.
    validate_password(password)

    user = User(
        tenant_id=invitation.tenant_id,
        email=invitation.email,
        hashed_password=hash_password(password),
        full_name=full_name,
        role=invitation.role,
    )
    session.add(user)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        # Email is unique portal-wide. An address already registered at
        # another firm cannot accept — and the invitation stays unused, so
        # the admin can revoke it and invite a different address.
        raise EmailAlreadyRegistered from exc

    invitation.accepted_at = datetime.now(UTC)
    session.add(invitation)

    audit.record(
        session,
        tenant_id=invitation.tenant_id,
        user_id=user.id,
        action=AuditAction.create,
        entity_type="user",
        entity_id=user.id,
        invitation_id=str(invitation.id),
        role=invitation.role.value,
    )
    logger.info("invitation_accepted tenant_id=%s", invitation.tenant_id)
    return user, create_access_token(user_id=user.id, tenant_id=invitation.tenant_id)
