"""Session state and security audit primitives. Callers own transactions."""
import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from fastapi import HTTPException
from sqlalchemy import select, update, func, or_
from models.security_model import UserSession, SessionRefreshToken, SecurityEvent, SecurityOutbox, SecurityPreference
from models.user_model import User
from models.otp_verification_model import VerificationOTP
from models.password_reset_otp_model import PasswordResetOTP

def now_utc():
    return datetime.now(timezone.utc).replace(tzinfo=None)

def token_digest(token):
    return hashlib.sha256(token.encode()).hexdigest()

def lock_user(db, user_id):
    return db.scalar(select(User).where(User.id == user_id).execution_options(populate_existing=True).with_for_update())

def eligible(user, *, verified=True):
    return bool(user and user.is_active and not user.is_deleted and (user.is_email_verified or not verified) and (user.account_id is None or (user.account and user.account.is_active and not user.account.is_deleted)))

def device_label(agent):
    agent = (agent or "")[:1000]
    browser = "Edge" if "Edg/" in agent else "Firefox" if "Firefox/" in agent else "Chrome" if "Chrome/" in agent else "Safari" if "Safari/" in agent else "Unknown browser"
    os = "Android" if "Android" in agent else "iOS" if "iPhone" in agent or "iPad" in agent else "Windows" if "Windows" in agent else "macOS" if "Macintosh" in agent else "Linux" if "Linux" in agent else "Unknown device"
    return f"{browser} on {os}"

def event(db, user_id, event_type, outcome="success", device=None, notify=False):
    row = SecurityEvent(user_id=user_id, event_type=event_type, outcome=outcome, device_label=device, created_at=now_utc())
    db.add(row)
    db.flush()
    if notify:
        db.add(SecurityOutbox(event_id=row.id, delivery_status="pending", attempts=0, next_attempt_at=now_utc()))
    return row

def notify_organization_admins(db, user, event_type):
    """Queue generic alerts only for current verified administrators."""
    from core.config import settings
    from models.user_role_model import UserRole
    if not settings.organization_security_alerts_enabled or not user.account_id or not eligible(user):
        return
    if event_type not in {"repeated_login_failures", "refresh_reuse"}:
        return
    admins = db.scalars(select(User).join(UserRole, User.user_role_id == UserRole.id).where(
        User.account_id == user.account_id, User.id != user.id,
        User.is_active.is_(True), User.is_deleted.is_(False),
        User.is_email_verified.is_(True), UserRole.is_system_role.is_(True),
        UserRole.is_deleted.is_(False), func.lower(UserRole.name) == "admin",
        or_(UserRole.account_id.is_(None), UserRole.account_id == user.account_id),
    ).order_by(User.id)).all()
    kind = "organization_" + event_type
    for admin in admins:
        # Serialize per organization/recipient on PostgreSQL without acquiring
        # additional user row locks in the authentication transaction.
        if db.get_bind().dialect.name == "postgresql":
            from sqlalchemy import text
            key = int.from_bytes(hashlib.sha256(
                f"security-alert:{admin.id}:{kind}".encode()).digest()[:8], "big", signed=True)
            db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})
        recent = db.scalar(select(SecurityEvent.id).where(
            SecurityEvent.user_id == admin.id, SecurityEvent.event_type == kind,
            SecurityEvent.device_label == str(user.account_id),
            SecurityEvent.created_at >= now_utc() - timedelta(hours=1),
        ).limit(1))
        if recent is None:
            event(db, admin.id, kind, "failed", device=str(user.account_id), notify=True)

def record_failed_login(db, user_id):
    """Serialize per-user alerts; callers own commit and response."""
    user = lock_user(db, user_id)
    if user is None or user.is_deleted:
        return
    event(db, user.id, "login_failed", "failed")
    if not eligible(user):
        return
    now = now_utc()
    recent = db.scalar(select(func.count(SecurityEvent.id)).where(
        SecurityEvent.user_id == user.id,
        SecurityEvent.event_type == "login_failed",
        SecurityEvent.created_at >= now - timedelta(minutes=15),
    ))
    if recent < 5:
        return
    previous = db.scalar(select(SecurityEvent.id).where(
        SecurityEvent.user_id == user.id,
        SecurityEvent.event_type == "repeated_login_failures",
        SecurityEvent.created_at >= now - timedelta(hours=1),
    ).limit(1))
    if previous is None:
        event(db, user.id, "repeated_login_failures", "failed", notify=True)
        notify_organization_admins(db, user, "repeated_login_failures")

def revoke_all(db, user, reason, notify=True):
    now = now_utc()
    user.session_version += 1
    db.execute(update(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None)).values(revoked_at=now, revoked_reason=reason))
    db.execute(update(VerificationOTP).where(VerificationOTP.user_id == user.id, VerificationOTP.consumed_at.is_(None), VerificationOTP.purpose.in_(["login_2fa", "two_factor_activation", "password_change", "two_factor_change"])).values(consumed_at=now))
    db.execute(update(PasswordResetOTP).where(PasswordResetOTP.user_id == user.id, PasswordResetOTP.consumed_at.is_(None)).values(consumed_at=now))
    event(db, user.id, reason, notify=notify)

def invalid_session():
    return HTTPException(401, "Invalid or expired session", headers={"WWW-Authenticate": "Bearer"})

def validate_session(db, user, sid):
    if not eligible(user):
        raise invalid_session()
    try:
        session_id = uuid.UUID(str(sid))
    except (ValueError, TypeError):
        raise invalid_session()
    row = db.get(UserSession, session_id)
    if not row or row.user_id != user.id or row.revoked_at is not None or row.expires_at <= now_utc() or row.session_version != user.session_version:
        raise invalid_session()
    return row

def issue_refresh(db, session):
    secret = secrets.token_urlsafe(48)
    db.add(SessionRefreshToken(session_id=session.id, token_hash=token_digest(secret), issued_at=now_utc(), expires_at=session.expires_at))
    return secret

def create_session(db, user_id, expected_version, agent):
    from core.security import create_access_token
    user = lock_user(db, user_id)
    if not eligible(user) or user.session_version != expected_version:
        raise invalid_session()
    now = now_utc()
    row = UserSession(user_id=user.id, session_version=user.session_version, device_label=device_label(agent), created_at=now, last_active_at=now, expires_at=now+timedelta(days=7))
    db.add(row)
    db.flush()
    secret = issue_refresh(db, row)
    preference = db.get(SecurityPreference, user.id)
    event(db, user.id, "login_success", device=row.device_label, notify=bool(preference and preference.new_login_alerts))
    access = create_access_token(str(user.id), user.session_version, str(row.id))
    db.commit()
    return access, secret, row.expires_at

def rotate_refresh(db, secret):
    from core.security import create_access_token
    if not secret or len(secret) > 200:
        raise invalid_session()
    digest = token_digest(secret)
    token = db.scalar(select(SessionRefreshToken).where(SessionRefreshToken.token_hash == digest))
    if not token:
        raise invalid_session()
    session = db.get(UserSession, token.session_id)
    if not session:
        raise invalid_session()
    # Always acquire the user lock before session/token locks; password changes
    # and revocations serialize with rotation.
    user = lock_user(db, session.user_id)
    if not eligible(user):
        raise invalid_session()
    session = db.scalar(select(UserSession).where(UserSession.id == session.id).execution_options(populate_existing=True).with_for_update())
    token = db.scalar(select(SessionRefreshToken).where(SessionRefreshToken.id == token.id).execution_options(populate_existing=True).with_for_update())
    now = now_utc()
    if not session or not token or session.revoked_at or session.expires_at <= now or session.session_version != user.session_version:
        raise invalid_session()
    if token.consumed_at:
        session.revoked_at = now
        session.revoked_reason = "refresh_reuse"
        event(db, user.id, "refresh_reuse", "failed", session.device_label, True)
        notify_organization_admins(db, user, "refresh_reuse")
        db.commit()
        raise invalid_session()
    if token.expires_at <= now:
        raise invalid_session()
    token.consumed_at = now
    session.last_active_at = now
    new_secret = issue_refresh(db, session)
    access = create_access_token(str(user.id), user.session_version, str(session.id))
    db.commit()
    return access, new_secret, session.expires_at
