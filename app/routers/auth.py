"""Login.

The only place in the app that touches the database without tenant context.
`users` has RLS, so an ordinary query here returns nothing — the lookup goes
through auth_lookup_user(), a SECURITY DEFINER function that returns three
columns and nothing else. Do not add a second route that does this.
"""

from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, EmailStr
from sqlalchemy import text

from app.db import unscoped_session
from app.security import create_access_token, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


@router.post("/login", response_model=TokenResponse)
def login(body: LoginRequest) -> TokenResponse:
    with unscoped_session() as session:
        row = session.execute(
            text("SELECT id, tenant_id, hashed_password FROM auth_lookup_user(:email)"),
            {"email": body.email},
        ).one_or_none()

    # Verify a dummy hash when the user is absent so that a missing account
    # and a wrong password take the same time. Otherwise the endpoint
    # becomes an email-enumeration oracle.
    hashed = row.hashed_password if row else "$2b$12$" + "." * 53
    ok = verify_password(body.password, hashed)

    if not row or not ok:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Incorrect email or password")

    return TokenResponse(
        access_token=create_access_token(
            user_id=UUID(str(row.id)), tenant_id=UUID(str(row.tenant_id))
        )
    )
