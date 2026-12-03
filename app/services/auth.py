"""Login, with throttling.

The only code path that reads the database without tenant context. `users`
has RLS, so an ordinary query returns nothing — the lookup goes through
auth_lookup_user(), a SECURITY DEFINER function returning three columns.
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import text
from sqlmodel import Session

from app.exceptions import InvalidCredentials, TooManyAttempts
from app.models import LoginAttempt
from app.security import create_access_token, verify_password

# A human mistyping their password a few times must not be locked out; a
# script trying a wordlist must be. These windows are the compromise.
MAX_FAILURES_PER_EMAIL = 10
MAX_FAILURES_PER_IP = 30
WINDOW = timedelta(minutes=15)

# Cost of a bcrypt verify against a hash that cannot match. Keeps a missing
# account indistinguishable in timing from a wrong password.
_DUMMY_HASH = "$2b$12$" + "." * 53


def _failures_since(session: Session, column: str, value: str, since: datetime) -> int:
    row = session.execute(
        text(f"""
            SELECT count(*) FROM login_attempts
             WHERE {column} = :value
               AND succeeded = false
               AND attempted_at > :since
        """),
        {"value": value, "since": since},
    ).one()
    return int(row[0])


def _check_not_throttled(session: Session, email: str, client_ip: str | None) -> None:
    since = datetime.now(UTC) - WINDOW

    # Counted by email whether or not the account exists, so the lockout
    # itself cannot be used to discover which addresses are registered.
    if _failures_since(session, "email", email, since) >= MAX_FAILURES_PER_EMAIL:
        raise TooManyAttempts
    if client_ip and _failures_since(session, "client_ip", client_ip, since) >= MAX_FAILURES_PER_IP:
        raise TooManyAttempts


def login(session: Session, *, email: str, password: str, client_ip: str | None) -> str:
    """Return an access token, or raise.

    Records every attempt, successful or not. The caller's transaction
    commits the record — including on failure, which is the whole point.
    """
    _check_not_throttled(session, email, client_ip)

    row = session.execute(
        text("SELECT id, tenant_id, hashed_password FROM auth_lookup_user(:email)"),
        {"email": email},
    ).one_or_none()

    # Always verify something, so a missing account costs the same as a
    # wrong password and the endpoint is not an enumeration oracle.
    ok = verify_password(password, row.hashed_password if row else _DUMMY_HASH)
    succeeded = bool(row) and ok

    session.add(LoginAttempt(email=email, client_ip=client_ip, succeeded=succeeded))
    # Committed here, deliberately, before any raise. The caller's session
    # rolls back on exception, so a failed attempt recorded the usual way
    # would be discarded — and a throttle that forgets every failure is no
    # throttle at all.
    session.commit()

    if not succeeded:
        raise InvalidCredentials

    return create_access_token(
        user_id=UUID(str(row.id)), tenant_id=UUID(str(row.tenant_id))
    )
