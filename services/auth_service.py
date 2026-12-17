from core.api_errors import CodedHTTPException, ErrorCode
import uuid

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from core.security import (
    verify_password,
    create_access_token,
    create_refresh_token,
    decode_token,
)

from repositories.user_repository import UserRepository
from repositories.verification_repository import VerificationRepository
from services.user_settings_service import get_or_create_user_settings
from services.verification_service import VerificationService
from services.account_security_service import event, lock_user


class LoginService:

    @staticmethod
    def _check_account_active(user):
        if not user.is_active or user.is_deleted:
            raise HTTPException(403, 'Employee account is inactive.')
        if user.account_id is not None:
            account = user.account
            if account is None or not account.is_active or account.is_deleted:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="This account is inactive.",
                )

    @staticmethod
    def _check_password_expiry(user):
        # No routine expiry; password hashes are unchanged.
        return None

    @staticmethod
    def _generate_tokens(user):

        return {
            "requires_2fa": False,
            "access_token": create_access_token(
                str(user.id), user.session_version
            ),
            "refresh_token": create_refresh_token(
                str(user.id), user.session_version
            ),
            "token_type": "bearer",
        }

    @staticmethod
    def login(
        db: Session,
        email: str,
        password: str,
        issue_tokens=None,
    ):

        user = UserRepository.get_by_email(
            db,
            email.strip().lower(),
        )

        if (
            not user
            or user.is_deleted
            or not verify_password(
                password,
                user.password_hash,
            )
        ):

            if user and not user.is_deleted:
                event(db, user.id, "login_failed", "failed")
                db.commit()
            raise CodedHTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password",
                headers={"WWW-Authenticate": "Bearer"},
                code=ErrorCode.INVALID_CREDENTIALS,
            )

        expected_hash = user.password_hash
        user = lock_user(db, user.id)
        if not user or user.password_hash != expected_hash:
            raise CodedHTTPException(401, 'Invalid email or password', code=ErrorCode.INVALID_CREDENTIALS)
        LoginService._check_account_active(user)
        LoginService._check_password_expiry(user)

        # Check whether 2FA is enabled.
        if get_or_create_user_settings(db, user.id, commit=False).two_factor_enabled:

            return VerificationService.send_otp(
                db=db,
                user_id=user.id,
                channel="email",
                purpose="login_2fa",
            )

        # 2FA disabled: Generate tokens immediately.
        if issue_tokens:
            return issue_tokens(user, user.session_version)
        tokens = LoginService._generate_tokens(user)
        event(db, user.id, 'login_success')
        db.commit()
        return tokens

    @staticmethod
    def verify_login_otp(
        db: Session,
        challenge_id: uuid.UUID,
        otp: str,
        issue_tokens=None,
    ):

        from models.otp_verification_model import VerificationOTP
        initial = db.get(VerificationOTP, challenge_id)
        if initial is None:
            raise CodedHTTPException(400, 'Invalid or expired login challenge', code=ErrorCode.INVALID_OTP)
        owner = lock_user(db, initial.user_id)
        if owner is None:
            raise CodedHTTPException(400, 'Invalid or expired login challenge', code=ErrorCode.INVALID_OTP)
        expected_version = owner.session_version
        record = VerificationRepository.get_by_id(
            db=db,
            challenge_id=challenge_id,
            purpose="login_2fa",
            channel="email",
        )

        if record is None:
            raise CodedHTTPException(
                status_code=400,
                detail="Invalid or expired login challenge",
                code=ErrorCode.INVALID_OTP,
            )

        user = VerificationService.verify_otp(
            db=db,
            user_id=record.user_id,
            channel="email",
            otp=otp,
            purpose="login_2fa",
            challenge_id=challenge_id,
        )

        if (
            user.is_deleted
            or not get_or_create_user_settings(db, user.id, commit=False).two_factor_enabled
            or not user.is_email_verified
        ):

            raise CodedHTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Login verification is no longer valid",
                code=ErrorCode.INVALID_OTP,
            )

        LoginService._check_account_active(user)
        LoginService._check_password_expiry(user)

        if issue_tokens:
            return issue_tokens(user, expected_version)
        user = lock_user(db, user.id)
        if not user or user.session_version != expected_version:
            raise CodedHTTPException(401, 'Login verification is no longer valid', code=ErrorCode.INVALID_OTP)
        LoginService._check_account_active(user)
        tokens = LoginService._generate_tokens(user)
        event(db, user.id, 'login_success')
        db.commit()
        return tokens

    @staticmethod
    def refresh_access_token(
        db: Session,
        refresh_token: str,
    ):

        payload = decode_token(
            token=refresh_token,
            expected_type="refresh",
        )

        user_id = payload.get("sub")

        # The JWT subject must be a valid UUID before it reaches SQLAlchemy.
        # A malformed subject should be treated as an invalid token, not a 500.
        try:
            user_uuid = uuid.UUID(str(user_id))
        except (ValueError, TypeError, AttributeError):
            raise CodedHTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid refresh token",
                headers={"WWW-Authenticate": "Bearer"},
                code=ErrorCode.SESSION_EXPIRED,
            )

        user = UserRepository.get_by_id(
            db,
            user_uuid,
        )

        if not user or user.is_deleted or not user.is_active or payload.get('sv', 0) != user.session_version:

            raise CodedHTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid refresh token",
                code=ErrorCode.SESSION_EXPIRED,
            )

        LoginService._check_account_active(user)
        LoginService._check_password_expiry(user)

        return {
            "access_token": create_access_token(
                str(user.id), user.session_version
            ),
            "token_type": "bearer",
        }