from fastapi import APIRouter, Depends, Request
from core.limiter import limiter
from sqlalchemy.orm import Session

from core.database import get_db
from controllers.forgot_password_controller import (
    ForgotPasswordController,
)
from schemas.forgot_password_schema import (
    ForgotPasswordRequest,
    ResetPasswordRequest,
)
from schemas.verification_schema import OtpSubmissionResponse

from core.openapi_responses import api_responses
from schemas import response_schema as contracts

router = APIRouter(
    prefix="/api/auth/forgot-password",
    tags=["Forgot Password"],
)


@router.post(
    "/send-otp",
    response_model=OtpSubmissionResponse,
    summary="Request a password recovery code",
    description="Returns a generic response to preserve account privacy.",
    responses=api_responses(422, 429),
)
@limiter.limit("5/minute")
def send_otp(
    request: Request,
    data: ForgotPasswordRequest,
    db: Session = Depends(get_db),
):
    return ForgotPasswordController.send_otp(
        db=db,
        email=str(data.email),
    )


@router.post("/reset",
    responses=api_responses(400, 422, 429, success=contracts.MessageResponse),
)
@limiter.limit("5/minute")
def reset_password(
    request: Request,
    data: ResetPasswordRequest,
    db: Session = Depends(get_db),
):
    return ForgotPasswordController.reset_password(
        db=db,
        email=str(data.email),
        otp=data.otp,
        new_password=data.new_password.get_secret_value(),
    )
