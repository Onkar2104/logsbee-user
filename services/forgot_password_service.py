import hashlib
import hmac
import secrets
import logging
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import select

from core.config import settings
from core.security import hash_password, verify_password
from models.password_reset_otp_model import PasswordResetOTP
from repositories.user_repository import UserRepository
from repositories.password_reset_repository import PasswordResetRepository
from repositories.password_history_repository import PasswordHistoryRepository
from core.external_email_client import EmailSubmissionUnknown
from services.email_delivery_router import (
    email_failure_category,
    recovery_email_configuration_issues,
    send_identity_otp,
)
from services.account_security_service import eligible, lock_user, revoke_all, now_utc

logger = logging.getLogger("uvicorn.error").getChild(__name__)


class ForgotPasswordService:

    @staticmethod
    def _hash_otp(user_id, otp: str) -> str:
        if len(settings.otp_hash_secret) < 32:
            raise HTTPException(503, 'Password recovery is unavailable')
        message = f"{user_id}:password_reset:{otp}"
        return hmac.new(
            settings.otp_hash_secret.encode(),
            message.encode(),
            hashlib.sha256,
        ).hexdigest()

    @staticmethod
    def send_otp(db: Session, email: str):
        # Configuration checks are identical for known and unknown addresses.
        issues = recovery_email_configuration_issues()
        if len(settings.otp_hash_secret) < 32:
            issues.append("OTP_HASH_SECRET (minimum 32 characters)")
        if issues:
            logger.error("Password recovery unavailable: check %s", ", ".join(issues))
            raise HTTPException(503, "Password recovery is temporarily unavailable")

        generic_response = {
            "resend_cooldown_seconds": settings.otp_resend_cooldown_seconds,
            "expires_in_seconds": settings.otp_expiry_seconds,
            "max_attempts": settings.otp_max_attempts,
            "message": (
                "If an account exists for this email, "
                "a password reset OTP will be sent."
            )
        }

        user = UserRepository.get_by_email(db, email.strip().lower())

        if not eligible(user):
            logger.info("Password recovery request suppressed: unknown or ineligible account")
            return generic_response
        user = lock_user(db, user.id)
        if not eligible(user):
            logger.info("Password recovery request suppressed: account no longer eligible")
            return generic_response

        now = now_utc()

        latest = PasswordResetRepository.get_latest(db, user.id)

        if latest and (
            now - latest.created_at.replace(tzinfo=None)
        ).total_seconds() < settings.otp_resend_cooldown_seconds:
            logger.info("Password recovery request suppressed: resend cooldown")
            return generic_response

        # Locking read avoids stale MySQL repeatable-read snapshots.
        recent = db.scalars(select(PasswordResetOTP.id).where(
            PasswordResetOTP.user_id == user.id,
            PasswordResetOTP.created_at >= now - timedelta(hours=1),
        ).limit(settings.otp_max_sends_per_hour).with_for_update()).all()
        if len(recent) >= settings.otp_max_sends_per_hour:
            logger.info("Password recovery request suppressed: hourly send quota")
            return generic_response
        otp = f"{secrets.randbelow(1_000_000):06d}"

        expires_at = now + timedelta(seconds=settings.otp_expiry_seconds)
        recipient = user.email
        record = PasswordResetOTP(
            user_id=user.id,
            otp_hash=ForgotPasswordService._hash_otp(
                user.id, otp
            ),
            created_at=now,
            expires_at=expires_at,
            attempts=0,
        )

        try:
            PasswordResetRepository.invalidate_pending(db, user.id)
            PasswordResetRepository.create(db, record)
            if settings.email_delivery_mode == "external":
                db.flush()
                email_event_id = str(record.id)
            db.commit()
        except Exception:
            db.rollback()
            raise

        try:
            send_identity_otp(
                recipient if settings.email_delivery_mode == "external" else user.email,
                otp, "password_reset_otp",
                email_event_id if settings.email_delivery_mode == "external" else "",
                now, expires_at,
            )
        except Exception as exc:
            logger.error("Password recovery OTP delivery failed: provider=%s reason=%s",
                         settings.email_delivery_mode if settings.email_delivery_mode == "external" else settings.email_provider.strip().lower(),
                         email_failure_category(exc))
            db.rollback()
            if isinstance(exc, EmailSubmissionUnknown):
                return generic_response
            # Failed delivery still consumes send quota and cooldown.
            record.consumed_at = now_utc()
            db.commit()
            return generic_response

        logger.info("Password recovery OTP accepted by configured email transport")
        return generic_response

    @staticmethod
    def reset_password(
        db: Session,
        email: str,
        otp: str,
        new_password: str,
    ):
        user = UserRepository.get_by_email(db, email.strip().lower())

        if user:
            user = lock_user(db, user.id)
        if not eligible(user):
            raise HTTPException(
                status_code=400,
                detail="Invalid or expired OTP",
            )

        now = now_utc()

        try:
            record = (
                db.query(PasswordResetOTP)
                .filter(
                    PasswordResetOTP.user_id == user.id,
                    PasswordResetOTP.consumed_at.is_(None),
                )
                .order_by(PasswordResetOTP.created_at.desc())
                .limit(1)
                .populate_existing()
                .with_for_update()
                .first()
            )

            if record and (record.expires_at.replace(tzinfo=None) <= now
                           or record.attempts >= settings.otp_max_attempts):
                record.consumed_at = now
                db.commit()
                raise HTTPException(400, "Invalid or expired OTP")
            if not record:
                raise HTTPException(
                    status_code=400,
                    detail="Invalid or expired OTP",
                )

            submitted_hash = ForgotPasswordService._hash_otp(
                user.id, otp
            )

            if not hmac.compare_digest(
                record.otp_hash, submitted_hash
            ):
                record.attempts += 1
                if record.attempts >= settings.otp_max_attempts:
                    record.consumed_at = now
                db.commit()
                raise HTTPException(
                    status_code=400,
                    detail="Invalid or expired OTP",
                )

            if verify_password(new_password, user.password_hash):
                raise HTTPException(
                    status_code=400,
                    detail="New password must differ from the current password",
                )

            history = PasswordHistoryRepository.get_last_five(
                db, user.id
            )

            for old_password in history:
                if verify_password(
                    new_password, old_password.password_hash
                ):
                    raise HTTPException(
                        status_code=400,
                        detail="You cannot reuse any of your last 5 passwords",
                    )

            PasswordHistoryRepository.add(
                db, user.id, user.password_hash
            )

            PasswordHistoryRepository.keep_last_five(
                db, user.id
            )

            user.password_hash = hash_password(new_password)
            user.password_expires_at = None
            revoke_all(db, user, 'password_reset')

            record.consumed_at = now

            db.commit()

            return {
                "message": "Password reset successfully. Please log in with your new password."
            }

        except HTTPException:
            raise
        except Exception:
            db.rollback()
            raise
