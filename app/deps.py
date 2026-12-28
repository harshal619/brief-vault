"""Request dependencies: identity, tenant context, and the scoped session.

Endpoints depend on `CurrentUser` and `DbSession`. They never construct a
Session themselves — that is the whole point of this module.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlmodel import Session, select

from app.db import tenant_session
from app.services.casetracking import CaseLookup, get_case_lookup
from app.storage import Storage, get_storage
from app.models import User
from app.config import get_settings
from app.exceptions import ImportDisabled, NotAuthenticated
from app.security import decode_access_token

bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Principal:
    user_id: UUID
    tenant_id: UUID


def get_principal(
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Principal:
    if creds is None:
        raise NotAuthenticated
    try:
        payload = decode_access_token(creds.credentials)
        return Principal(user_id=UUID(payload["sub"]), tenant_id=UUID(payload["tid"]))
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise NotAuthenticated("Invalid token") from exc


def get_session(
    principal: Annotated[Principal, Depends(get_principal)],
) -> Iterator[Session]:
    """A Session bound to the caller's tenant for the whole request.

    SET LOCAL lives inside this transaction, so it cannot leak onto another
    tenant's request when the connection returns to the pool.
    """
    with tenant_session(principal.tenant_id) as session:
        yield session


DbSession = Annotated[Session, Depends(get_session)]


def get_current_user(
    session: DbSession,
    principal: Annotated[Principal, Depends(get_principal)],
) -> User:
    user = session.exec(select(User).where(User.id == principal.user_id)).first()
    if user is None or not user.is_active:
        # RLS also hides users from other tenants, so a token whose tenant
        # does not match lands here too.
        raise NotAuthenticated("User not found or inactive")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


StorageDep = Annotated[Storage, Depends(get_storage)]

CaseLookupDep = Annotated[CaseLookup, Depends(get_case_lookup)]


def require_import_enabled() -> None:
    """The import routes exist only when an aggregator is really configured.

    Without one, get_case_lookup falls back to FixtureLookup — and a fixture
    that creates real-looking briefs with invented parties and hearing dates
    is the wrong thing to have switched on in a legal product. Set
    AGGREGATOR_BASE_URL and AGGREGATOR_API_KEY to turn these back on.
    """
    settings = get_settings()
    if not (settings.aggregator_base_url and settings.aggregator_api_key):
        raise ImportDisabled


ImportEnabled = Annotated[None, Depends(require_import_enabled)]
