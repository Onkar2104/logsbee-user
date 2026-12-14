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


router = APIRouter(
    prefix="/api/auth/login",
    tags=["Authentication"],
)


@router.post(
    "/password",
    response_model=LoginResponse,
    responses={502: {"description": "Two-factor email submission failed or could not be confirmed"}},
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


@router.post("/refresh")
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
