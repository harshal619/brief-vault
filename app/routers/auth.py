"""Login endpoint. HTTP only — the logic is in app.services.auth."""

from fastapi import APIRouter, Request
from pydantic import BaseModel, EmailStr, Field

from app.db import unscoped_session
from app.services import auth as auth_service

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    # EmailStr caps at a sane length, but bound it explicitly anyway so an
    # oversized value is rejected before it reaches bcrypt or the database.
    email: EmailStr = Field(max_length=320)
    # 72 bytes is bcrypt's hard ceiling; beyond it the tail is silently
    # ignored, so it is bounded here.
    #
    # Deliberately NO min_length. A minimum belongs on registration and
    # password change, never on login: enforced here it would permanently
    # lock out any account whose password predates a policy change, and it
    # would answer short attempts with 422 instead of 401 — telling an
    # attacker the policy and making those attempts distinguishable.
    password: str = Field(max_length=72)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


@router.post("/login", response_model=TokenResponse)
def login(body: LoginRequest, request: Request) -> TokenResponse:
    with unscoped_session() as session:
        token = auth_service.login(
            session,
            email=body.email,
            password=body.password,
            client_ip=request.client.host if request.client else None,
        )
    return TokenResponse(access_token=token)
