"""Restricted verification recovery; never issues authentication credentials."""
from fastapi import HTTPException
from core.security import verify_password
from repositories.user_repository import UserRepository
from services.account_security_service import lock_user
from services.verification_service import VerificationService


def recover_email(db, email, password, otp=None):
    user = UserRepository.get_by_email(db, email.strip().lower())
    if not user or user.is_deleted or not verify_password(password, user.password_hash):
        raise HTTPException(401, "Invalid email or password")
    expected_hash = user.password_hash
    user = lock_user(db, user.id)
    if not user or user.password_hash != expected_hash or user.is_deleted or not user.is_active:
        raise HTTPException(403, "Verification recovery unavailable")
    account = user.account
    if account is not None:
        if account.is_deleted or not (account.is_active or account.registration_pending):
            raise HTTPException(403, "Contact your organization administrator")
        if not account.is_email_verified:
            role = user.user_role
            if (not account.registration_pending or not account.email or not role
                    or not role.is_system_role or role.is_deleted or role.name.lower() != "admin"
                    or role.account_id not in (None, user.account_id)):
                raise HTTPException(403, "Contact your organization administrator")
            purpose = "account_email_verification"
            destination = account.email
        else:
            purpose = "email_verification"
            destination = user.email
    else:
        purpose = "email_verification"
        destination = user.email
    if purpose == "email_verification" and user.is_email_verified:
        return {"next_step": "sign_in", "message": "Email already verified. Sign in to continue."}
    if otp is None:
        result = VerificationService.send_otp(db, user.id, "email", purpose=purpose,
                                               destination_override=destination)
        return {**result, "next_step": purpose}
    VerificationService.verify_otp(db, user.id, "email", otp, purpose=purpose)
    if purpose == "account_email_verification":
        return {"next_step": "email_verification", "message": "Organization email verified. Request your personal email code."}
    return {"next_step": "sign_in", "message": "Email verified. Sign in to continue."}
