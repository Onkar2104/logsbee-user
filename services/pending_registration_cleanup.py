"""Expire registrations without cascading into accounts or business records."""
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select

from models.account_model import Account
from models.account_product_model import AccountProduct
from models.employee_audit_model import audit
from models.employee_invitation_model import EmployeeInvitation
from models.otp_verification_model import VerificationOTP
from models.user_model import User
from models.user_product_model import UserProduct
from models.user_role_model import UserRole
from core.config import settings
from core.external_email_client import EmailSubmissionRejected
from services.email_delivery_router import email_failure_category, send_registration_expiration_email

log = logging.getLogger(__name__)


def _aware_utc(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _naive_utc(value):
    return _aware_utc(value).replace(tzinfo=None)


def _dependency_count(db, model, column, account_id):
    return db.scalar(select(func.count()).select_from(model).where(column == account_id)) or 0


def expire_pending_registration(db, account: Account, now, *, dry_run=False):
    """Expire a locked reservation, keeping rows and unrelated records intact."""
    now = _aware_utc(now)
    if (
        account.registration_status != "pending"
        or account.is_active
        or account.is_deleted
        or account.registration_expires_at is None
        or _aware_utc(account.registration_expires_at) > now
    ):
        return {"expired": 0, "conflicts": 0}

    admin = db.scalar(
        select(User)
        .join(UserRole, User.user_role_id == UserRole.id)
        .where(
            User.account_id == account.account_id,
            UserRole.is_system_role.is_(True),
            UserRole.name == "admin",
            User.is_deleted.is_(False),
            User.is_email_verified.is_(False),
        )
        .order_by(User.created_at, User.id)
        .limit(1)
        .with_for_update()
    )

    # A verification request and expiration both lock the account row first.
    # Keep this guard as defense in depth for legacy or manually repaired rows.
    verified_member = db.scalar(
        select(User.id).where(
            User.account_id == account.account_id,
            User.is_deleted.is_(False),
            User.is_email_verified.is_(True),
        ).limit(1)
    )
    if verified_member:
        log.warning("Pending registration has a verified member; preserving account_id=%s", account.account_id)
        return {"expired": 0, "conflicts": 1}

    dependencies = {
        "members": _dependency_count(db, User, User.account_id, account.account_id),
        "account_products": _dependency_count(db, AccountProduct, AccountProduct.account_id, account.account_id),
        "invitations": _dependency_count(db, EmployeeInvitation, EmployeeInvitation.account_id, account.account_id),
    }
    user_products = _dependency_count(db, UserProduct, UserProduct.user_id, admin.id) if admin else 0
    has_conflicts = not admin or dependencies["members"] != 1 or any(
        dependencies[name] for name in ("account_products", "invitations")
    ) or user_products > 0

    if dry_run:
        return {"expired": 1, "conflicts": int(has_conflicts)}

    # The account and administrator remain as historical rows. Soft deletion,
    # token-version bumping and email archival make this registration inert
    # while allowing the same administrator address to register again.
    if admin:
        db.execute(
            delete(VerificationOTP).where(
                VerificationOTP.user_id == admin.id,
                VerificationOTP.channel == "email",
                VerificationOTP.purpose.in_(("email_verification", "account_email_verification")),
            )
        )
        admin.email = f"expired-registration-{admin.id.hex}@invalid.docsbee"
        admin.is_active = False
        admin.is_deleted = True
        admin.session_version += 1
        admin.updated_at = _naive_utc(now)
        admin.deleted_at = _naive_utc(now)
        admin.deletion_reason = "Unverified organization registration expired"

    account.normalized_name = None
    account.registration_status = "expired"
    account.registration_expired_at = now
    account.registration_reminder_status = "expired"
    account.registration_reminder_next_attempt_at = None
    account.is_active = False
    account.is_deleted = True
    account.deleted_at = _naive_utc(now)

    audit(
        db,
        account.account_id,
        admin.id if admin else account.account_id,
        admin.id if admin else None,
        "registration_expired_cleanup_conflict" if has_conflicts else "registration_expired",
        {"dependency_counts": dependencies, "user_products": user_products},
    )
    if has_conflicts:
        log.warning("Expired registration retained related records for manual review account_id=%s", account.account_id)
    return {"expired": 1, "conflicts": int(has_conflicts)}


def release_expired_registration_names(db, now, *, dry_run=False, limit=100):
    now = _aware_utc(now)
    rows = db.scalars(
        select(Account)
        .where(
            Account.normalized_name.is_not(None),
            Account.registration_status == "pending",
            Account.registration_expires_at.is_not(None),
            Account.registration_expires_at <= now,
            Account.is_active.is_(False),
            Account.is_deleted.is_(False),
        )
        .order_by(Account.registration_expires_at, Account.account_id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()
    expired = conflicts = 0
    for account in rows:
        result = expire_pending_registration(db, account, now, dry_run=dry_run)
        expired += result["expired"]
        conflicts += result["conflicts"]
    if not dry_run:
        db.commit()
    return {"expired_registrations": expired, "cleanup_conflicts": conflicts}


def send_registration_expiration_reminders(db, now, *, dry_run=False, limit=100):
    now = _aware_utc(now)
    window_end = now + timedelta(minutes=settings.registration_expiration_reminder_minutes)
    rows = db.scalars(
        select(Account)
        .where(
            Account.registration_status == "pending",
            Account.is_active.is_(False),
            Account.is_deleted.is_(False),
            Account.registration_expires_at > now,
            Account.registration_expires_at <= window_end,
            Account.registration_reminder_sent_at.is_(None),
            (Account.registration_reminder_status.is_(None) | (Account.registration_reminder_status != "queued")),
            Account.registration_reminder_attempts < 5,
            (Account.registration_reminder_next_attempt_at.is_(None)
             | (Account.registration_reminder_next_attempt_at <= now)),
        )
        .order_by(Account.registration_expires_at, Account.account_id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    ).all()
    if dry_run:
        return {"reminders_due": len(rows), "reminders_sent": 0, "reminders_failed": 0}

    sent = queued = failed = 0
    for account in rows:
        admin = db.scalar(
            select(User)
            .join(UserRole, User.user_role_id == UserRole.id)
            .where(
                User.account_id == account.account_id,
                UserRole.is_system_role.is_(True),
                UserRole.name == "admin",
                User.is_deleted.is_(False),
                User.is_active.is_(False),
                User.is_email_verified.is_(False),
            )
            .order_by(User.created_at, User.id)
            .limit(1)
        )
        if admin is None:
            account.registration_reminder_status = "conflict"
            account.registration_reminder_last_error = "ADMIN_UNAVAILABLE"
            account.registration_reminder_next_attempt_at = None
            db.commit()
            failed += 1
            log.warning("Registration reminder skipped for unresolved account_id=%s", account.account_id)
            continue

        account.registration_reminder_attempts += 1
        account.registration_reminder_status = "sending"
        account.registration_reminder_last_error = None
        account.registration_reminder_next_attempt_at = now + timedelta(minutes=10)
        db.commit()
        expires_at = _aware_utc(account.registration_expires_at)
        verify_url = (
            settings.frontend_app_url.rstrip("/")
            + "/register?resume=" + str(account.account_id)
            + "&admin=" + str(admin.id)
        )
        try:
            if not settings.frontend_app_url:
                raise EmailSubmissionRejected("FRONTEND_APP_URL is required for registration reminders")
            accepted_by_queue = send_registration_expiration_email(
                admin.email,
                " ".join(filter(None, (admin.first_name, admin.last_name))),
                account.name,
                expires_at,
                verify_url,
                account.account_id,
            )
            if accepted_by_queue:
                account.registration_reminder_status = "queued"
                queued += 1
            else:
                account.registration_reminder_status = "sent"
                account.registration_reminder_sent_at = now
                sent += 1
            account.registration_reminder_next_attempt_at = None
            db.commit()
        except Exception as exc:
            account.registration_reminder_status = "failed"
            account.registration_reminder_last_error = email_failure_category(exc)[:40]
            delay = min(20, 5 * (2 ** max(0, account.registration_reminder_attempts - 1)))
            account.registration_reminder_next_attempt_at = now + timedelta(minutes=delay)
            db.commit()
            failed += 1
            log.warning("Registration reminder delivery failed for account_id=%s", account.account_id)
    counts = {"reminders_due": len(rows), "reminders_sent": sent, "reminders_failed": failed}
    if settings.email_delivery_mode == "external":
        counts["reminders_queued"] = queued
    return counts
