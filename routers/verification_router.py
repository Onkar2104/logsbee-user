from fastapi import APIRouter, Depends, HTTPException, Request
from core.limiter import limiter
from sqlalchemy.orm import Session
from uuid import UUID

from core.database import get_db
from schemas.auth_schema import LoginRequest
from repositories.user_repository import UserRepository
from core.security import verify_password
from services.account_security_service import lock_user
from pydantic import Field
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


class PreloginEmailVerification(LoginRequest):
    otp: str | None = Field(default=None, pattern=r"^[0-9]{6}$")


@router.post("/verification/prelogin")
@limiter.limit("5/minute")
def verify_before_login(request: Request, data: PreloginEmailVerification, db: Session = Depends(get_db)):
    user = UserRepository.get_by_email(db, str(data.email).strip().lower())
    if not user or user.is_deleted or not verify_password(data.password.get_secret_value(), user.password_hash):
        raise HTTPException(401, "Invalid email or password")
    expected_hash = user.password_hash
    user = lock_user(db, user.id)
    if not user or user.password_hash != expected_hash or user.is_deleted or not user.is_active:
        raise HTTPException(401, "Invalid email or password")
    if user.account is not None and (user.account.is_deleted or not user.account.is_active):
        raise HTTPException(403, "Complete organization registration or contact your administrator")
    if user.is_email_verified:
        return {"message": "Email already verified", "is_email_verified": True}
    if data.otp is None:
        return VerificationController.send_email_otp(db, user.id)
    result = VerificationController.verify_email_otp(db, user.id, data.otp)
    return {**result, "is_email_verified": True}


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
    user = lock_user(db, user_id)
    # Public UUID route is retained only for initial organization registration.
    if not user or user.is_deleted or not user.account or user.account.is_deleted or user.account.is_active or not user.account.is_email_verified or user.created_by is not None or user.is_email_verified:
        raise HTTPException(404, 'Pending registration not found')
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
