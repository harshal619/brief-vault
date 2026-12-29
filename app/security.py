"""Password hashing and access tokens."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import bcrypt
import jwt

from app.config import get_settings
from app.exceptions import PasswordTooLong

settings = get_settings()


BCRYPT_MAX_BYTES = 72

# Every token we sign carries a type, and every reader checks it. Both are
# signed with the same secret, so without this an invitation link — handed
# out by email or WhatsApp, and far more exposed than a session token —
# would be accepted anywhere a bearer token is read.
TOKEN_ACCESS = "access"
TOKEN_INVITE = "invite"


def _check_length(plain: str) -> bytes:
    """bcrypt ignores everything past byte 72.

    Left unchecked, a 100-character passphrase is silently reduced to its
    first 72 bytes — and any two passphrases sharing that prefix both
    authenticate. Note bytes, not characters: Devanagari and other
    multi-byte text hits the ceiling far sooner than it looks.
    """
    encoded = plain.encode()
    if len(encoded) > BCRYPT_MAX_BYTES:
        raise PasswordTooLong
    return encoded


def hash_password(plain: str) -> str:
    return bcrypt.hashpw(_check_length(plain), bcrypt.gensalt()).decode()


def verify_password(plain: str, hashed: str) -> bool:
    encoded = plain.encode()
    if len(encoded) > BCRYPT_MAX_BYTES:
        # We refuse to hash anything longer, so no stored hash can match.
        # Rejecting here reveals only the length the caller already chose.
        return False
    try:
        return bcrypt.checkpw(encoded, hashed.encode())
    except (ValueError, TypeError):
        # Malformed hash in the database — treat as a failed login, never
        # as a crash that reveals which accounts have bad data.
        return False


def create_access_token(user_id: UUID, tenant_id: UUID) -> str:
    """Mint a token carrying both identity and tenant.

    tenant_id is embedded so every later request can set tenant context
    without touching the database first. It is signed, so a client cannot
    swap in another tenant's id.
    """
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "tid": str(tenant_id),
        "typ": TOKEN_ACCESS,
        "iat": now,
        "exp": now + timedelta(minutes=settings.access_token_ttl_minutes),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict:
    payload = jwt.decode(
        token, settings.jwt_secret, algorithms=[settings.jwt_algorithm]
    )
    if payload.get("typ") != TOKEN_ACCESS:
        # An invitation token is signed with the same key. Without this
        # check, holding one would be holding a session.
        raise jwt.InvalidTokenError("wrong token type")
    return payload


def create_invite_token(invitation_id: UUID, tenant_id: UUID, ttl_days: int) -> str:
    """The credential in an invitation link.

    It carries the tenant id because the person accepting has no session:
    verifying our own signature is what turns an untrusted URL into a
    tenant id the request may safely adopt. That is the whole reason
    accepting an invitation needs no SECURITY DEFINER function.

    It deliberately has no `sub`: there is no user yet.
    """
    now = datetime.now(UTC)
    payload = {
        "inv": str(invitation_id),
        "tid": str(tenant_id),
        "typ": TOKEN_INVITE,
        "iat": now,
        "exp": now + timedelta(days=ttl_days),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_invite_token(token: str) -> dict:
    payload = jwt.decode(
        token, settings.jwt_secret, algorithms=[settings.jwt_algorithm]
    )
    if payload.get("typ") != TOKEN_INVITE:
        raise jwt.InvalidTokenError("wrong token type")
    return payload
