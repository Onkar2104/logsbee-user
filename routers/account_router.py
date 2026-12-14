from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from uuid import UUID
from sqlalchemy.orm import Session

from controllers.account_controller import AccountController
from core.database import get_db
from core.auth_dependencies import get_current_user, get_optional_current_user
from core.limiter import limiter
from schemas.account_schema import (
    AccountRegistrationCreate,
    RegistrationResendRequest,
    RegistrationResponse,
    OrganizationNameUpdate,
)
from services.account_name_service import AccountNameService
from services.account_registration_service import AccountRegistrationService
from schemas.verification_schema import VerificationResponse

router = APIRouter(prefix="/api/accounts", tags=["Accounts"])


@router.get("/organization-name-availability")
@limiter.limit("60/minute")
def organization_name_availability(
    request: Request,
    name: str = Query(min_length=1, max_length=600),
    db: Session = Depends(get_db),
    current_user=Depends(get_optional_current_user),
):
    try:
        available = AccountRegistrationService.organization_name_available(
            db, name, exclude_account_id=current_user.account_id if current_user else None
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return {"available": available}


@router.post(
    "/register",
    response_model=RegistrationResponse,
    description="Saves the registration and reports whether the transport accepted the verification email.",
    status_code=status.HTTP_201_CREATED,
)
@limiter.limit("10/hour")
def register_account(
    request: Request,
    data: AccountRegistrationCreate,
    db: Session = Depends(get_db),
):
    return AccountController.register_account(db, data)


@router.get("/register/status")
@limiter.limit("60/minute")
def registration_status(
    request: Request,
    account_id: UUID = Query(),
    admin_user_id: UUID = Query(),
    db: Session = Depends(get_db),
):
    return AccountRegistrationService.get_registration_status(db, account_id, admin_user_id)


@router.post(
    "/register/resend-otp",
    response_model=VerificationResponse,
    summary="Request another registration verification code",
    responses={502: {"description": "Email submission failed or could not be confirmed"}},
)
@limiter.limit("3/minute")
def resend_registration_otp(
    request: Request,
    data: RegistrationResendRequest,
    db: Session = Depends(get_db),
):
    return AccountController.resend_registration_otp(db, data.account_id, data.verification_type)


@router.patch("/me/name")
@limiter.limit("10/hour")
def rename_current_organization(
    request: Request,
    data: OrganizationNameUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    return AccountNameService.rename_current_account(db, current_user, data.name)
