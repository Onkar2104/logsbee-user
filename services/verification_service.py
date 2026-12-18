from core.api_errors import CodedHTTPException, ErrorCode
import hashlib
import hmac
import secrets
import uuid
import logging

from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import select

from core.config import settings

from models.otp_verification_model import VerificationOTP
from models.account_model import Account
from models.user_model import User

from core.external_email_client import EmailSubmissionUnknown
from services.email_delivery_router import OtpTemplate, email_failure_category, send_identity_otp
from services.account_security_service import lock_user

# from providers.whatsapp_provider import WhatsAppProvider

from repositories.user_repository import UserRepository
from repositories.verification_repository import VerificationRepository
from services.user_settings_service import get_or_create_user_settings

logger = logging.getLogger(__name__)


def utc_now() -> datetime:
    # MySQL DATETIME stores naive timestamps.
    # All timestamps are maintained in UTC.
    return datetime.now(timezone.utc).replace(tzinfo=None)


class VerificationService:

    ALLOWED_PURPOSES = {
        "email": {"email_verification", "login_2fa", "two_factor_activation", "password_change", "two_factor_change"},
        "whatsapp": {"phone_verification"},
    }

    @staticmethod
    def _lock_registration_account(db: Session, user_id, purpose: str):
        if purpose != "email_verification":
            return
        account_id = db.scalar(select(User.account_id).where(User.id == user_id))
        if account_id is not None:
            db.execute(
                select(Account.account_id)
                .where(Account.account_id == account_id)
                .with_for_update()
            ).scalar_one_or_none()

    @staticmethod
    def _ensure_registration_not_expired(user, now):
        account = user.account
        if account is None or account.registration_status != "pending":
            if account is not None and account.registration_status == "expired":
                raise HTTPException(status_code=410, detail="Registration expired. Start a new registration.")
            return
        expires_at = account.registration_expires_at
        expires_at = expires_at.replace(tzinfo=timezone.utc) if expires_at and expires_at.tzinfo is None else expires_at
        if account.normalized_name is None or expires_at is None or expires_at <= now:
            raise HTTPException(status_code=410, detail="Registration expired. Start a new registration.")

   

    @staticmethod
    def _hash_otp(
        user_id: uuid.UUID,
        channel: str,
        otp: str,
        purpose: str,
    ) -> str:

        if len(settings.otp_hash_secret) < 32:
            raise HTTPException(
                status_code=500,
                detail="OTP security is not configured",
            )

        message = (
            f"{user_id}:{channel}:{purpose}:{otp}"
        ).encode()

        return hmac.new(
            settings.otp_hash_secret.encode(),
            message,
            hashlib.sha256,
        ).hexdigest()

   

    @staticmethod
    def _get_user(
        db: Session,
        user_id: uuid.UUID,
    ):

        user = UserRepository.get_by_id(db, user_id)

        if user is None or user.is_deleted:
            raise HTTPException(
                status_code=404,
                detail="User not found",
            )

        return user


    @staticmethod
    def _validate_purpose(
        channel: str,
        purpose: str,
    ):

        allowed = VerificationService.ALLOWED_PURPOSES.get(
            channel,
            set(),
        )

        if purpose not in allowed:
            raise HTTPException(
                status_code=400,
                detail="Invalid verification purpose",
            )

  

    @staticmethod
    def send_otp(
        db: Session,
        user_id: uuid.UUID,
        channel: str,
        purpose: str = "email_verification",
        destination_override: str | None = None,
    ):

        VerificationService._validate_purpose(
            channel,
            purpose,
        )

        VerificationService._lock_registration_account(db, user_id, purpose)
        user = lock_user(db, user_id)
        if user is None or user.is_deleted:
            raise HTTPException(404, "User not found")

        if channel == "email":

            if (
                purpose == "email_verification"
                and user.is_email_verified
            ):
                raise HTTPException(
                    status_code=400,
                    detail="Email is already verified",
                )

            if (
                purpose in {"login_2fa", "two_factor_activation", "password_change", "two_factor_change"}
                and not user.is_email_verified
            ):
                raise CodedHTTPException(
                    status_code=403,
                    detail="Please verify your email first",
                    code=ErrorCode.EMAIL_NOT_VERIFIED,
                )

            destination = destination_override or user.email

        elif channel == "whatsapp":

            if (
                purpose == "phone_verification"
                and user.is_contact_verified
            ):
                raise HTTPException(
                    status_code=400,
                    detail="Phone number is already verified",
                )
            
            if (
                purpose == "login_2fa"
                and not user.is_contact_verified
            ):
                raise HTTPException(
                    status_code=403,
                    detail="Please verify your contact first",
                )

            if not user.contact:
                raise HTTPException(
                    status_code=400,
                    detail="User has no phone number",
                )

            destination = user.contact

        else:
            raise HTTPException(
                status_code=400,
                detail="Unsupported verification channel",
            )

        now = utc_now()

        if purpose == "email_verification":
            VerificationService._ensure_registration_not_expired(user, datetime.now(timezone.utc))

    
        latest = VerificationRepository.get_latest(
            db,
            user_id,
            channel,
            purpose,
        )

        if latest is not None:

            cooldown_end = latest.created_at + timedelta(
                seconds=settings.otp_resend_cooldown_seconds
            )

            if now < cooldown_end:
                raise CodedHTTPException(
                    status_code=429,
                    detail="Please wait before requesting another OTP",
                    headers={"Retry-After": str(max(1, int((cooldown_end-now).total_seconds())+1))},
                    code=ErrorCode.OTP_COOLDOWN_ACTIVE,
                )

    
        recent = db.scalars(select(VerificationOTP.id).where(
            VerificationOTP.user_id == user_id,
            VerificationOTP.channel == channel,
            VerificationOTP.purpose == purpose,
            VerificationOTP.created_at >= now - timedelta(hours=1),
        ).limit(settings.otp_max_sends_per_hour).with_for_update()).all()
        if len(recent) >= settings.otp_max_sends_per_hour:
            raise HTTPException(429, "Too many verification code requests. Try again later")

        otp = f"{secrets.randbelow(1_000_000):06d}"

        otp_expires_at = now + timedelta(seconds=settings.otp_expiry_seconds)
        pending_registration = purpose == "email_verification" and user.account is not None and user.account.registration_status == "pending"
        if pending_registration:
            reservation_expiry = user.account.registration_expires_at
            reservation_expiry = reservation_expiry.replace(tzinfo=timezone.utc) if reservation_expiry.tzinfo is None else reservation_expiry.astimezone(timezone.utc)
            otp_expires_at = min(otp_expires_at.replace(tzinfo=timezone.utc), reservation_expiry).replace(tzinfo=None)

        record = VerificationOTP(
            user_id=user_id,
            channel=channel,
            purpose=purpose,
            otp_hash=VerificationService._hash_otp(
                user_id,
                channel,
                otp,
                purpose,
            ),
            created_at=now,
            expires_at=otp_expires_at,
            attempts=0,
        )

        try:

            VerificationRepository.revoke_pending(
                db,
                user_id,
                channel,
                purpose,
                now,
            )

            VerificationRepository.create(
                db,
                record,
            )

            if settings.email_delivery_mode == "external" and channel == "email":
                db.flush()
                email_event_id = str(record.id)
            db.commit()
            if settings.email_delivery_mode == "internal" or channel != "email":
                db.refresh(record)

        except Exception:

            db.rollback()
            raise

      
        try:

            if channel == "email":

                template: OtpTemplate = {
                    "email_verification": "registration_otp" if pending_registration else "email_verification_otp",
                    "login_2fa": "login_otp",
                    "two_factor_activation": "two_factor_otp",
                    "two_factor_change": "two_factor_otp",
                    "password_change": "password_change_otp",
                }[purpose]
                send_identity_otp(
                    destination, otp, template,
                    email_event_id if settings.email_delivery_mode == "external" else str(record.id),
                    now, otp_expires_at,
                )

            # elif channel == "whatsapp":
            #     WhatsAppProvider.send_otp(
            #         destination,
            #         otp,
            #     )

        except Exception as exc:
            logger.error(
                "OTP delivery failed: channel=%s purpose=%s provider=%s reason=%s",
                channel, purpose, settings.email_delivery_mode if settings.email_delivery_mode == "external" else settings.email_provider,
                email_failure_category(exc),
            )

            # A timeout can still produce a usable email. Keep the committed challenge.
            if isinstance(exc, EmailSubmissionUnknown):
                raise HTTPException(502, "Could not confirm verification email submission") from None

            try:
                record.consumed_at = utc_now()

                VerificationRepository.save(
                    db,
                    record,
                )

                db.commit()

            except Exception:
                db.rollback()

            raise HTTPException(
                status_code=502,
                detail="Could not send verification code",
            ) from None

    
        if purpose == "login_2fa":

            return {
                "resend_cooldown_seconds": settings.otp_resend_cooldown_seconds,
                "expires_in_seconds": settings.otp_expiry_seconds,
                "requires_2fa": True,
                "challenge_id": email_event_id if settings.email_delivery_mode == "external" else str(record.id),
                "message": f"OTP sent to your registered {channel} address",
            }

        return {
            "message": f"Verification code sent via {channel}",
            "resend_cooldown_seconds": settings.otp_resend_cooldown_seconds,
            "expires_in_seconds": settings.otp_expiry_seconds,
            "max_attempts": settings.otp_max_attempts
        }



    @staticmethod
    def verify_otp(
        db: Session,
        user_id: uuid.UUID,
        channel: str,
        otp: str,
        purpose: str = "email_verification",
        challenge_id: uuid.UUID | None = None,
    ):

        VerificationService._validate_purpose(
            channel,
            purpose,
        )

        # Serialize with OTP issuance and other sensitive actions.
        VerificationService._lock_registration_account(db, user_id, purpose)
        user = lock_user(db, user_id)
        if user is None or user.is_deleted:
            raise HTTPException(404, "User not found")

  
        if purpose == "email_verification":
            if user.is_email_verified:
                return {"message": "Already verified"}

        elif purpose == "phone_verification":

            if user.is_contact_verified:
                return {"message": "Already verified"}

        elif purpose == "two_factor_activation":
            if not user.is_email_verified:
                raise CodedHTTPException(status_code=403, detail="Email is not verified", code=ErrorCode.EMAIL_NOT_VERIFIED)
            if get_or_create_user_settings(db, user.id, commit=False).two_factor_enabled:
                return {"message": "Two-factor authentication is already enabled"}

        elif purpose == "login_2fa":

            if not get_or_create_user_settings(db, user.id, commit=False).two_factor_enabled:
                raise HTTPException(
                    status_code=400,
                    detail="Two-factor authentication is not enabled",
                )

            if not user.is_email_verified:
                raise CodedHTTPException(
                    status_code=403,
                    detail="Email is not verified",
                    code=ErrorCode.EMAIL_NOT_VERIFIED,
                )


        now = utc_now()

        if purpose == "email_verification":
            VerificationService._ensure_registration_not_expired(user, datetime.now(timezone.utc))

        try:

        
            if challenge_id is not None:

                record = VerificationRepository.get_by_id(
                    db=db,
                    challenge_id=challenge_id,
                    purpose=purpose,
                    channel=channel,
                )

                if (
                    record is None
                    or record.user_id != user_id
                ):
                    raise CodedHTTPException(
                        status_code=400,
                        detail="Invalid or expired OTP",
                        code=ErrorCode.INVALID_OTP,
                    )

            else:

                record = VerificationRepository.get_latest(
                    db,
                    user_id,
                    channel,
                    purpose,
                )

            if (
                record is None
                or record.consumed_at is not None
            ):
                raise CodedHTTPException(
                    status_code=400,
                    detail="No active OTP. Request a new code",
                    code=ErrorCode.OTP_EXPIRED,
                )

            
            if now >= record.expires_at:

                record.consumed_at = now

                VerificationRepository.save(
                    db,
                    record,
                )

                db.commit()

                raise CodedHTTPException(
                    status_code=400,
                    detail="OTP has expired. Request a new code",
                    code=ErrorCode.OTP_EXPIRED,
                )

          
            if record.attempts >= settings.otp_max_attempts:

                record.consumed_at = now

                VerificationRepository.save(
                    db,
                    record,
                )

                db.commit()

                raise HTTPException(
                    status_code=429,
                    detail="Maximum attempts reached. Request a new code",
                )

           
            expected_hash = VerificationService._hash_otp(
                user_id,
                channel,
                otp,
                purpose,
            )

            if not hmac.compare_digest(
                expected_hash,
                record.otp_hash,
            ):

                record.attempts += 1

                if (
                    record.attempts
                    >= settings.otp_max_attempts
                ):
                    record.consumed_at = now

                VerificationRepository.save(
                    db,
                    record,
                )

                db.commit()

                raise CodedHTTPException(
                    status_code=400,
                    detail="Invalid OTP",
                    code=ErrorCode.INVALID_OTP,
                )

          
            record.attempts = 0
            record.consumed_at = now

        
            if purpose == "two_factor_activation":
                get_or_create_user_settings(db, user.id, commit=False).two_factor_enabled = True
            elif purpose == "email_verification":
                user.is_email_verified = True
                if (
                    user.account is not None
                    and not user.account.is_active
                    and not user.account.is_deleted
                ):
                    user.account.is_active = True
                    user.account.registration_status = "verified"
                    user.account.registration_expires_at = None
                    user.account.registration_expired_at = None
                    user.account.registration_reminder_status = "verified"
                    user.account.registration_reminder_next_attempt_at = None
                    user.is_active = True

            elif purpose == "phone_verification":

                user.is_contact_verified = True

            VerificationRepository.save(
                db,
                record,
            )

            db.commit()

            if purpose == "login_2fa":
                return user

            return {
                "message": f"{channel} verification successful"
            }

        except HTTPException:
            raise

        except Exception:

            db.rollback()
            raise
