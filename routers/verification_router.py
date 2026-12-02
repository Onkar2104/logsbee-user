from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import EmailStr, SecretStr, Field
from services.email_verification_recovery import recover_email
from core.limiter import limiter
from sqlalchemy.orm import Session
from uuid import UUID

from core.database import get_db
from schemas.verification_schema import (
    OTPRequest,
    VerificationResponse,
)
from controllers.verification_controller import VerificationController
from core.auth_dependencies import get_current_user

router = APIRouter(
    prefix="/api/users",
    tags=["Verification"],
)


@router.post("/me/two-factor/email")
def manage_two_factor_email(
    request: OTPRequest,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    raise HTTPException(409, "Use the password-confirmed security settings flow.")


@router.post("/me/verification/email")
@limiter.limit("5/minute")
def verify_my_email(
    request: Request,
    data: OTPRequest,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    if current_user.is_email_verified:
        return {"message": "Already verified", "is_email_verified": True}
    if data.otp is None:
        return VerificationController.send_email_otp(db, current_user.id)
    result = VerificationController.verify_email_otp(db, current_user.id, data.otp)
    return {**result, "is_email_verified": True}


class EmailRecoveryRequest(OTPRequest):
    email: EmailStr
    password: SecretStr = Field(min_length=1, max_length=128)


@router.post("/verification/recover")
@limiter.limit("5/minute")
def recover_verification(
    request: Request,
    response: Response,
    data: EmailRecoveryRequest,
    db: Session = Depends(get_db),
):
    response.headers["Cache-Control"] = "no-store"
    return recover_email(db, data.email, data.password.get_secret_value(), data.otp)


@router.post(
    "/{user_id}/verification/email",
    response_model=VerificationResponse,
)
@limiter.limit("5/minute")
def email_verification(
    request: Request,
    user_id: UUID,
    data: OTPRequest,
    db: Session = Depends(get_db),
):
    if data.otp is None:
        return VerificationController.send_email_otp(
            db, user_id
        )

    return VerificationController.verify_email_otp(
        db, user_id, data.otp
    )


# @router.post(
#     "/{user_id}/verification/whatsapp",
#     response_model=VerificationResponse,
# )
# def whatsapp_verification(
#     user_id: UUID,
#     request: OTPRequest,
#     db: Session = Depends(get_db),
# ):
#     if request.otp is None:
#         return VerificationController.send_whatsapp_otp(
#             db, user_id
#         )

#     return VerificationController.verify_whatsapp_otp(
#         db, user_id, request.otp
#     )


@router.delete("/me/two-factor")
def disable_two_factor(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    raise HTTPException(409, "Use the password-confirmed security settings flow.")
