"""Login endpoint. HTTP only — the logic is in app.services.auth."""

from uuid import UUID

from fastapi import APIRouter, Request
from pydantic import BaseModel, EmailStr, Field

from app.db import unscoped_session
from app.deps import CurrentUser
from app.services import auth as auth_service
from app.services import onboarding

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


class RegisterRequest(BaseModel):
    firm_name: str = Field(min_length=1, max_length=300)
    full_name: str = Field(min_length=1, max_length=200)
    email: EmailStr = Field(max_length=320)
    # Only the ceiling is enforced here; the policy itself lives in
    # app.services.onboarding so it is applied identically by any future
    # password-change route.
    password: str = Field(max_length=72)


class RegisterResponse(BaseModel):
    tenant_id: UUID
    access_token: str
    token_type: str = "bearer"


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


@router.post("/register", response_model=RegisterResponse, status_code=201)
def register(body: RegisterRequest) -> RegisterResponse:
    """Create a firm and its first admin user.

    Unauthenticated by design — this is the self-serve signup path. See
    the onboarding service for why it needs no SECURITY DEFINER function.
    """
    with unscoped_session() as session:
        tenant_id, token = onboarding.register_firm(
            session,
            firm_name=body.firm_name,
            full_name=body.full_name,
            email=body.email,
            password=body.password,
        )
    return RegisterResponse(tenant_id=tenant_id, access_token=token)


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


class MeResponse(BaseModel):
    """Who is signed in. Deliberately narrow — id, name, email and role.

    The role is here because the UI has to know whether to offer a delete
    button. That is presentation only: the service layer refuses the
    action regardless of what the interface shows, so a user who forges
    this response gains nothing.
    """

    id: UUID
    email: EmailStr
    full_name: str
    role: str


@router.get("/me", response_model=MeResponse)
def me(user: CurrentUser) -> MeResponse:
    return MeResponse(
        id=user.id, email=user.email, full_name=user.full_name, role=user.role.value
    )
