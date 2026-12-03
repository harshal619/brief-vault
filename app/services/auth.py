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

# Per-ACCOUNT lockout, not rate limiting. These are different mechanisms
# and only one of them belongs here:
#
#   Request-rate shaping is the gateway's job (WAF / ALB / CloudFront). By
#   the time a request reaches this function it has already cost a worker
#   thread, a pooled connection and a query — an app cannot defend itself
#   against volume.
#
#   But a gateway counts requests; it does not know whether a login
#   FAILED, and cannot key on an email inside a JSON body. Credential
#   stuffing — 10,000 botnet IPs sending one request each at one account —
#   looks like nothing at all to a per-IP limiter. Only we can see that one
#   account absorbed 10,000 failures. That is why this stays.
#
# There is deliberately no per-IP throttle here: it duplicates the gateway
# AND misfires behind a load balancer, where request.client.host is the
# balancer's address and a platform-wide counter would lock out every
# tenant at once.
#
# 50 rather than 10: bcrypt at cost 12 is ~100ms, so even 50 attempts per
# quarter-hour makes a wordlist hopeless, while a lawyer mistyping a
# password on a bad morning is never locked out of their own files.
MAX_FAILURES_PER_EMAIL = 50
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


def _check_not_throttled(session: Session, email: str) -> None:
    """Checked BEFORE the bcrypt verify, so a locked-out attempt costs one
    indexed query rather than ~100ms of hashing."""
    since = datetime.now(UTC) - WINDOW

    # Counted by email whether or not the account exists, so the lockout
    # itself cannot be used to discover which addresses are registered.
    if _failures_since(session, "email", email, since) >= MAX_FAILURES_PER_EMAIL:
        raise TooManyAttempts


def login(session: Session, *, email: str, password: str, client_ip: str | None) -> str:
    """Return an access token, or raise.

    Records every attempt, successful or not. The caller's transaction
    commits the record — including on failure, which is the whole point.
    """
    _check_not_throttled(session, email)

    row = session.execute(
        text("SELECT id, tenant_id, hashed_password FROM auth_lookup_user(:email)"),
        {"email": email},
    ).one_or_none()

    # Always verify something, so a missing account costs the same as a
    # wrong password and the endpoint is not an enumeration oracle.
    ok = verify_password(password, row.hashed_password if row else _DUMMY_HASH)
    succeeded = bool(row) and ok

    # client_ip is recorded but NOT throttled on. Behind a load balancer it
    # is currently the balancer's address, not the caller's — it only
    # becomes meaningful once X-Forwarded-For is handled. Kept because a
    # failed-login trail is worth having in a legal product regardless.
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
