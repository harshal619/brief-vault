"""Self-serve registration: a new firm and its first admin user.

Runs without tenant context, like login — but needs NO new SECURITY
DEFINER function, which matters because there is exactly one of those and
it should stay that way.

The trick is ordering. `tenants` has no RLS (it is the root of the
hierarchy), so the row can be inserted with no context. Once it exists we
know its id, and the same transaction adopts it as the tenant context —
after which inserting the first user is an ordinary tenant-scoped write
that the RLS policy approves on its own terms. No bypass, no escalation.
"""

import logging
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from app.config import get_settings
from app.exceptions import EmailAlreadyRegistered, WeakPassword
from app.models import Tenant, User, UserRole
from app.security import BCRYPT_MAX_BYTES, create_access_token, hash_password

logger = logging.getLogger("lawit.onboarding")
settings = get_settings()

# Checked case-insensitively against the whole password, not as substrings:
# rejecting anything *containing* "law" would block good passphrases from
# the very professionals using this product.
_OBVIOUS = {
    "password", "password1", "12345678", "123456789", "1234567890",
    "qwertyuiop", "letmein123", "advocate123", "lawyer123", "admin1234",
}


def validate_password(password: str) -> None:
    """NIST SP 800-63B shape: length over composition.

    No "must contain a symbol" rule — those push people toward
    Passw0rd! and measurably reduce entropy. Length and a blocklist do
    more work.
    """
    if len(password) < settings.password_min_length:
        raise WeakPassword(
            f"Password must be at least {settings.password_min_length} characters"
        )
    if len(password.encode()) > BCRYPT_MAX_BYTES:
        raise WeakPassword(f"Password must be at most {BCRYPT_MAX_BYTES} bytes")
    if password.lower().strip() in _OBVIOUS:
        raise WeakPassword("That password is too common")


def register_firm(
    session: Session, *, firm_name: str, full_name: str, email: str, password: str
) -> tuple[UUID, str]:
    """Create a tenant and its first admin. Returns (tenant_id, token)."""
    validate_password(password)

    tenant = Tenant(name=firm_name)
    session.add(tenant)
    session.flush()

    # Adopt the tenant we just created, so the user insert satisfies the
    # RLS WITH CHECK the ordinary way.
    session.execute(
        text("SELECT set_config('app.current_tenant', :t, true)"),
        {"t": str(tenant.id)},
    )

    user = User(
        tenant_id=tenant.id,
        email=email,
        hashed_password=hash_password(password),
        full_name=full_name,
        # The first user administers the firm; there is nobody to invite them.
        role=UserRole.admin,
    )
    session.add(user)
    try:
        session.flush()
    except IntegrityError as exc:
        session.rollback()
        # Email is unique portal-wide, so this fires across tenants too.
        # The message stays generic either way: confirming that an address
        # is registered elsewhere would leak which firms use the product.
        raise EmailAlreadyRegistered from exc

    logger.info("firm_registered tenant_id=%s", tenant.id)
    return tenant.id, create_access_token(user_id=user.id, tenant_id=tenant.id)
