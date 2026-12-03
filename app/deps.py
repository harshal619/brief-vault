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
from app.storage import Storage, get_storage
from app.models import User
from app.exceptions import NotAuthenticated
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
