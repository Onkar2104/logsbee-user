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
from models.user_role_model import UserRole

from providers.email_provider import EmailProvider, delivery_failure_reason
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
        "email": {"email_verification", "account_email_verification", "login_2fa", "two_factor_activation", "password_change", "two_factor_change"},
        "whatsapp": {"phone_verification"},
    }

   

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
    def _lock_registration_account(db, user, purpose):
        if purpose not in {"email_verification", "account_email_verification"} or user.account_id is None:
            return None
        account = db.scalar(select(Account).where(Account.account_id == user.account_id)
                            .execution_options(populate_existing=True).with_for_update())
        if account is None or account.is_deleted or not user.is_active:
            raise HTTPException(403, "Organization or user unavailable")
        if not account.is_active:
            if not account.registration_pending:
                raise HTTPException(403, "Organization unavailable")
            role = db.get(UserRole, user.user_role_id, populate_existing=True)
            initial = db.scalar(select(User.id).where(User.account_id == account.account_id,
                User.created_by.is_(None)).order_by(User.created_at, User.id).limit(1))
            if (initial != user.id or role is None or role.is_deleted or not role.is_system_role
                or role.name.lower() != "admin" or role.account_id not in (None, account.account_id)):
                raise HTTPException(403, "Initial administrator verification required")
        return account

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

        user = lock_user(db, user_id)
        if user is None or user.is_deleted:
            raise HTTPException(404, "User not found")
        VerificationService._lock_registration_account(db, user, purpose)

        if channel == "email":

            if purpose == "account_email_verification":
                if user.account is None or user.account.is_email_verified or user.account.is_deleted:
                    raise HTTPException(status_code=400, detail="Organization email is already verified or unavailable")
                if not destination_override:
                    raise HTTPException(status_code=400, detail="Organization email is required")
            elif purpose == "email_verification" and user.account is not None and not user.account.is_email_verified:
                raise HTTPException(status_code=403, detail="Verify the organization email first")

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
                raise HTTPException(
                    status_code=403,
                    detail="Please verify your email first",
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
                raise HTTPException(
                    status_code=429,
                    detail="Please wait before requesting another OTP",
                    headers={"Retry-After": str(max(1, int((cooldown_end-now).total_seconds())+1))},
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
            expires_at=now + timedelta(
                seconds=settings.otp_expiry_seconds
            ),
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

         
            db.commit()
            db.refresh(record)

        except Exception:

            db.rollback()
            raise

      
        try:

            if channel == "email":

                EmailProvider.send_otp(
                    destination,
                    otp,
                )

            # elif channel == "whatsapp":
            #     WhatsAppProvider.send_otp(
            #         destination,
            #         otp,
            #     )

        except Exception as exc:
            logger.error(
                "OTP delivery failed: channel=%s purpose=%s provider=%s reason=%s",
                channel, purpose, settings.email_provider if channel == "email" else channel,
                delivery_failure_reason(exc),
            )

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
                "challenge_id": str(record.id),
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
        user = lock_user(db, user_id)
        if user is None or user.is_deleted:
            raise HTTPException(404, "User not found")
        VerificationService._lock_registration_account(db, user, purpose)

  
        if purpose == "account_email_verification":
            if user.account is None or user.account.is_email_verified or user.account.is_deleted:
                return {"message": "Organization email is already verified or unavailable"}
        elif purpose == "email_verification":
            if user.account is not None and not user.account.is_email_verified:
                raise HTTPException(status_code=403, detail="Verify the organization email first")
            if user.is_email_verified:
                return {"message": "Already verified"}

        elif purpose == "phone_verification":

            if user.is_contact_verified:
                return {"message": "Already verified"}

        elif purpose == "two_factor_activation":
            if not user.is_email_verified:
                raise HTTPException(status_code=403, detail="Email is not verified")
            if get_or_create_user_settings(db, user.id, commit=False).two_factor_enabled:
                return {"message": "Two-factor authentication is already enabled"}

        elif purpose == "login_2fa":

            if not get_or_create_user_settings(db, user.id, commit=False).two_factor_enabled:
                raise HTTPException(
                    status_code=400,
                    detail="Two-factor authentication is not enabled",
                )

            if not user.is_email_verified:
                raise HTTPException(
                    status_code=403,
                    detail="Email is not verified",
                )


        now = utc_now()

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
                    raise HTTPException(
                        status_code=400,
                        detail="Invalid or expired OTP",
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
                raise HTTPException(
                    status_code=400,
                    detail="No active OTP. Request a new code",
                )

            
            if now >= record.expires_at:

                record.consumed_at = now

                VerificationRepository.save(
                    db,
                    record,
                )

                db.commit()

                raise HTTPException(
                    status_code=400,
                    detail="OTP has expired. Request a new code",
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

                raise HTTPException(
                    status_code=400,
                    detail="Invalid OTP",
                )

          
            record.attempts = 0
            record.consumed_at = now

        
            if purpose == "account_email_verification":
                user.account.is_email_verified = True
            elif purpose == "two_factor_activation":
                get_or_create_user_settings(db, user.id, commit=False).two_factor_enabled = True
            elif purpose == "email_verification":
                user.is_email_verified = True
                if (
                    user.account is not None
                    and user.account.is_email_verified
                    and user.account.registration_pending
                    and user.is_active
                    and not user.account.is_active
                    and not user.account.is_deleted
                ):
                    user.account.is_active = True
                    user.account.registration_pending = False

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