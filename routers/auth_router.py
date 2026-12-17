from fastapi import APIRouter, Depends, Request, HTTPException
from core.config import settings
from sqlalchemy.orm import Session

from core.database import get_db
from core.limiter import limiter

from controllers.auth_controller import LoginController

from schemas.auth_schema import (
    LoginRequest,
    LoginResponse,
    VerifyLoginOTPRequest,
    RefreshTokenRequest,
)


from core.openapi_responses import api_responses, LEGACY_LOGIN_EXAMPLES
from schemas import response_schema as contracts

router = APIRouter(
    prefix="/api/auth/login",
    tags=["Authentication"],
)


@router.post(
    "/password",
    response_model=LoginResponse,
    responses=api_responses(400, 401, 403, 409, 422, 429, 502, examples=LEGACY_LOGIN_EXAMPLES, description="Tokens or a two-factor challenge"),
)
@limiter.limit("5/minute")
def login(
    request: Request,
    credentials: LoginRequest,
    db: Session = Depends(get_db),
):

    if not settings.security_legacy_tokens_enabled:
        raise HTTPException(409, 'Use the managed browser authentication flow')
    return LoginController.login(
        db,
        credentials,
    )


@router.post(
    "/verify-otp",
    response_model=LoginResponse,
    responses=api_responses(400, 401, 403, 409, 422, 429, examples={"authenticated": LEGACY_LOGIN_EXAMPLES["authenticated"]}),
)
@limiter.limit("5/minute")
def verify_login_otp(
    request: Request,
    credentials: VerifyLoginOTPRequest,
    db: Session = Depends(get_db),
):

    if not settings.security_legacy_tokens_enabled:
        raise HTTPException(409, 'Use the managed browser authentication flow')
    return LoginController.verify_login_otp(
        db,
        credentials,
    )


@router.post("/refresh",
    responses=api_responses(401, 403, 409, 422, success=contracts.AccessTokenResponse),
)
def refresh_token(
    request: RefreshTokenRequest,
    db: Session = Depends(get_db),
):

    if not settings.security_legacy_tokens_enabled:
        raise HTTPException(409, 'Use the managed browser authentication flow')
    return LoginController.refresh_token(
        db=db,
        refresh_token=request.refresh_token,
    )
