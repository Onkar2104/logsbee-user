"""Run once from a scheduled job, after Alembic upgrade. No OTP/token data in alerts."""
import argparse
import logging
from datetime import timedelta
from sqlalchemy import select, delete
from core.config import settings
from core.database import SessionLocal, engine
from services.security_worker_lock import security_worker_lock
from models.security_model import SecurityEvent, SecurityOutbox, UserSession, SessionRefreshToken
from models.user_model import User
from models import register_all
from services.account_security_service import now_utc
from core.external_email_client import close_external_email_client
from services.email_delivery_router import send_security_email
from services.pending_registration_cleanup import (
    release_expired_registration_names,
    send_registration_expiration_reminders,
)

log = logging.getLogger(__name__)
LABELS = {
    "login_success": "New sign-in",
    "password_changed": "Password changed",
    "password_reset": "Password reset",
    "two_factor_enabled": "Two-factor authentication enabled",
    "two_factor_disabled": "Two-factor authentication disabled",
    "other_sessions_revoked": "Other devices signed out",
    "all_sessions_revoked": "All sessions signed out",
    "refresh_reuse": "Possible session credential reuse detected",
}

def run_cycle(db, *, limit=25, dry_run=False):
    now = now_utc()
    cutoff = now - timedelta(days=settings.security_activity_retention_days)
    reservation_result = (
        release_expired_registration_names(db, now, dry_run=dry_run)
        if settings.registration_cleanup_enabled
        else {"expired_registrations": 0, "cleanup_conflicts": 0}
    )
    reminder_result = (
        send_registration_expiration_reminders(db, now, dry_run=dry_run)
        if settings.registration_expiration_reminder_enabled
        else {"reminders_due": 0, "reminders_sent": 0, "reminders_failed": 0}
    )
    security_enabled = settings.security_notification_worker_enabled
    pending = select(SecurityOutbox.id).where(SecurityOutbox.delivery_status == "pending", SecurityOutbox.next_attempt_at <= now).order_by(SecurityOutbox.next_attempt_at).limit(limit)
    if dry_run:
        return {"pending": len(list(db.scalars(pending))) if security_enabled else 0, **reservation_result, **reminder_result, "dry_run": True}
    if not security_enabled:
        return {**reservation_result, **reminder_result}
    sent = queued = failed = skipped = 0
    for _ in range(limit):
        row = db.scalar(select(SecurityOutbox).where(SecurityOutbox.delivery_status=="pending", SecurityOutbox.next_attempt_at<=now_utc()).order_by(SecurityOutbox.next_attempt_at).limit(1).with_for_update(skip_locked=True))
        if row is None:
            db.rollback()
            break
        event = db.get(SecurityEvent, row.event_id)
        user = db.get(User, event.user_id) if event else None
        label = LABELS.get(event.event_type) if event else None
        if not user or user.is_deleted or not user.is_email_verified or not label or event.created_at < cutoff:
            row.delivery_status = "skipped"
            skipped += 1
        else:
            try:
                if send_security_email(user.email, label, event.created_at, row.id):
                    row.delivery_status = "queued"
                    queued += 1
                else:
                    row.delivery_status = "sent"
                    row.delivered_at = now_utc()
                    sent += 1
            except Exception:
                # A provider failure never rolls back the original security action.
                row.attempts += 1
                row.delivery_status = "failed" if row.attempts >= 5 else "pending"
                row.next_attempt_at = now_utc() + timedelta(minutes=min(60, 2**row.attempts))
                log.warning("Security email delivery failed for outbox id=%s", row.id)
                failed += 1
        db.commit()
    old_events = select(SecurityEvent.id).where(SecurityEvent.created_at < cutoff)
    db.execute(delete(SecurityOutbox).where(SecurityOutbox.event_id.in_(old_events)))
    deleted = db.execute(delete(SecurityEvent).where(SecurityEvent.created_at < cutoff)).rowcount
    expired = select(UserSession.id).where(UserSession.expires_at < cutoff)
    db.execute(delete(SessionRefreshToken).where(SessionRefreshToken.session_id.in_(expired)))
    db.execute(delete(UserSession).where(UserSession.expires_at < cutoff))
    db.commit()
    result = {"sent": sent, "failed": failed, "skipped": skipped, "expired_events": deleted, **reservation_result, **reminder_result}
    if settings.email_delivery_mode == "external":
        result["queued"] = queued
    return result

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if not any((settings.security_notification_worker_enabled, settings.registration_cleanup_enabled, settings.registration_expiration_reminder_enabled)) and not args.dry_run:
        print("Scheduled worker disabled")
        return
    with security_worker_lock(engine) as connection:
        if connection is None:
            print({"status": "already_running"})
            return
        # Bind the session to the same physical connection that owns the lock.
        # Session commits must not return the connection to the pool.
        with SessionLocal(bind=connection) as db:
            result = run_cycle(db, dry_run=args.dry_run)
            print(result)
            if result.get("failed", 0) or result.get("reminders_failed", 0):
                raise SystemExit(1)

if __name__ == "__main__":
    try:
        main()
    finally:
        close_external_email_client()
