from fastapi import APIRouter, Depends, HTTPException, Request
from core.limiter import limiter
from sqlalchemy.orm import Session
from uuid import UUID

from core.database import get_db
from schemas.verification_schema import (
    OTPRequest,
    EmailVerificationResponse,
    OtpSubmissionResponse,
    VerificationResponse,
)
from controllers.verification_controller import VerificationController
from core.auth_dependencies import get_current_user

from core.openapi_responses import api_responses

router = APIRouter(
    prefix="/api/users",
    tags=["Verification"],
)


@router.post("/me/two-factor/email", deprecated=True, status_code=409,
    responses=api_responses(401, 403, 409, 422),
)
def manage_two_factor_email(
    request: OTPRequest,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    raise HTTPException(409, "Use the password-confirmed security settings flow.")


@router.post(
    "/me/verification/email",
    response_model=EmailVerificationResponse | OtpSubmissionResponse,
    summary="Request an email verification code or verify the submitted code",
    responses=api_responses(400, 401, 403, 404, 410, 422, 429, 502),
)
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


@router.post(
    "/{user_id}/verification/email",
    response_model=VerificationResponse,
    summary="Request or verify a registration email code",
    responses=api_responses(400, 403, 404, 410, 422, 429, 502),
)
@limiter.limit("5/minute")
def email_verification(
    user_id: UUID,
    request: Request,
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


@router.delete("/me/two-factor", deprecated=True, status_code=409,
    responses=api_responses(401, 403, 409),
)
def disable_two_factor(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    raise HTTPException(409, "Use the password-confirmed security settings flow.")
