from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.security import hash_password
from models.account_model import Account
from models.user_model import User
from repositories.user_repository import UserRepository
from schemas.account_schema import AccountRegistrationCreate
from core.config import settings
from services.verification_service import VerificationService
from services.organization_name import normalize_organization_name
from services.pending_registration_cleanup import expire_pending_registration


class AccountRegistrationService:
    @staticmethod
    def organization_name_available(db: Session, name: str, exclude_account_id=None):
        _, key = normalize_organization_name(name)
        now = datetime.now(timezone.utc)
        query = select(Account.account_id).where(
            Account.normalized_name == key,
            or_(Account.registration_expires_at.is_(None), Account.registration_expires_at > now),
        )
        if exclude_account_id is not None:
            query = query.where(Account.account_id != exclude_account_id)
        return db.scalar(query.limit(1)) is None

    @staticmethod
    def register_account(db: Session, data: AccountRegistrationCreate):
        admin_email = data.admin.email.strip().lower()
        display_name, normalized_name = normalize_organization_name(data.name)
        now = datetime.now(timezone.utc)

        if not AccountRegistrationService.organization_name_available(db, display_name):
            db.rollback()
            raise HTTPException(status_code=409, detail="Organization name is already registered.")

        # Release expired pending reservations in the same transaction that
        # attempts to claim the name. The unique index arbitrates concurrent
        # claims; losers roll back both this release and their new account.
        expired_by_name = db.scalars(
            select(Account).where(
                Account.normalized_name == normalized_name,
                Account.registration_status == "pending",
                Account.is_active.is_(False),
                Account.is_deleted.is_(False),
                Account.registration_expires_at.is_not(None),
                Account.registration_expires_at <= now,
            )
            .order_by(Account.account_id)
            .with_for_update()
        ).all()
        for expired in expired_by_name:
            expire_pending_registration(db, expired, now)

        existing_user = UserRepository.get_by_email(db, admin_email)
        if existing_user and existing_user.account_id:
            pending_account = db.scalar(
                select(Account).where(Account.account_id == existing_user.account_id).with_for_update()
            )
            if pending_account:
                expire_pending_registration(db, pending_account, now)
                db.flush()
                existing_user = UserRepository.get_by_email(db, admin_email)
        if existing_user:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account already exists with the Admin email address.",
            )

        admin_role = UserRepository.get_by_user_role(db, "admin")
        if admin_role is None:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="System Admin role is not configured.",
            )

        account = Account(
            name=display_name,
            normalized_name=normalized_name,
            created_at=now,
            registration_expires_at=now + timedelta(hours=settings.registration_reservation_hours),
            registration_status="pending",
            registration_reminder_status="pending",
            is_active=False,
            created_by=None,
        )

        try:
            db.add(account)
            db.flush()

            admin = User(
                account_id=account.account_id,
                first_name=data.admin.first_name.strip(),
                last_name=data.admin.last_name.strip(),
                email=admin_email,
                contact=data.admin.contact,
                password_hash=hash_password(data.admin.password.get_secret_value()),
                user_role_id=admin_role.id,
                created_by=None,
                is_email_verified=False,
                is_contact_verified=False,
                is_active=False,
            )
            db.add(admin)
            db.commit()
            db.refresh(account)
            db.refresh(admin)
        except IntegrityError:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account already exists with these details.",
            ) from None
        except Exception:
            db.rollback()
            raise

        email_sent = True
        try:
            VerificationService.send_otp(
                db,
                admin.id,
                "email",
                purpose="email_verification",
            )
        except HTTPException:
            email_sent = False

        return {
            "account_id": account.account_id,
            "admin_user_id": admin.id,
            "organization_name": account.name,
            "admin_email": admin.email,
            "registration_status": "pending",
            "registration_expires_at": account.registration_expires_at,
            "verification_email_sent": email_sent,
            "message": "Organization registered. Verify the administrator email to activate the organization." if email_sent else "Organization registration is saved, but the administrator verification email could not be sent. Resend the code to continue.",
        }

    @staticmethod
    def resend_registration_otp(db: Session, account_id, verification_type: str):
        account = db.scalar(select(Account).where(Account.account_id == account_id).with_for_update())
        generic_message = "If this registration is pending, a verification code has been sent."

        if account is None or account.is_deleted:
            return {"message": generic_message}

        if (
            account.registration_status != "pending"
            or
            account.registration_expires_at is None
            or _as_utc(account.registration_expires_at) <= datetime.now(timezone.utc)
            or account.normalized_name is None
        ):
            raise HTTPException(status_code=410, detail="Registration expired. Start a new registration.")

        admin = db.scalar(
            select(User).where(
                User.account_id == account.account_id,
                User.is_deleted.is_(False),
            ).order_by(User.created_at.asc())
        )
        if admin is None or account.is_active:
            return {"message": generic_message}

        if verification_type == "admin":
            if admin.is_email_verified:
                return {"message": "Admin email is already verified."}
            VerificationService.send_otp(
                db,
                admin.id,
                "email",
                purpose="email_verification",
            )
        else:
            raise HTTPException(status_code=400, detail="Invalid verification type")

        return {"message": generic_message}

    @staticmethod
    def get_registration_status(db: Session, account_id, admin_user_id):
        row = db.execute(
            select(Account, User)
            .join(User, User.account_id == Account.account_id)
            .where(Account.account_id == account_id, User.id == admin_user_id)
        ).one_or_none()
        if row is None:
            raise HTTPException(404, "Registration not found.")
        account, admin = row
        state = account.registration_status or ("verified" if account.is_active else "expired")
        if state == "pending" and account.registration_expires_at is not None and _as_utc(account.registration_expires_at) <= datetime.now(timezone.utc):
            state = "expired"
        return {
            "status": state,
            "organization_name": account.name,
            "administrator_email": admin.email if not admin.email.startswith("expired-registration-") else None,
            "expires_at": account.registration_expires_at,
        }


def _as_utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
