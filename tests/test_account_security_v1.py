"""No production DB or real email. Test session lifecycle on disposable SQLite."""
import uuid
from datetime import timedelta
import pytest
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session
from fastapi import HTTPException

@pytest.fixture
def db(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "account-security-test-only-not-for-production")
    monkeypatch.setenv("OTP_HASH_SECRET", "test-otp-secret-never-use-in-production")
    from models import register_all
    from models.base import Base
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()

def create_user(db, email=None):
    from models.user_model import User
    from models.user_role_model import UserRole
    role = UserRole(name="test-role", is_system_role=True)
    db.add(role)
    db.flush()
    user = User(first_name="Sample", last_name="Test", email=email or f"{uuid.uuid4()}@example.com", password_hash="unused", user_role_id=role.id, is_active=True, is_email_verified=True, session_version=0)
    db.add(user)
    db.commit()
    return user

def test_rotation_and_reuse_revoke_only_affected_session(db):
    from services.account_security_service import create_session, rotate_refresh, validate_session, token_digest
    from core.security import decode_token
    from models.security_model import SessionRefreshToken, SecurityEvent, SecurityOutbox
    user = create_user(db)
    access, first, expiry = create_session(db, user.id, 0, "Chrome/1 Windows")
    other, _, _ = create_session(db, user.id, 0, "Firefox/1 Linux")
    sid = decode_token(access, "access")["sid"]
    assert db.scalar(select(SessionRefreshToken.token_hash).where(SessionRefreshToken.session_id==uuid.UUID(sid))) == token_digest(first)
    rotated, second, next_expiry = rotate_refresh(db, first)
    assert first != second and next_expiry == expiry
    assert decode_token(rotated, "access")["sid"] == sid
    with pytest.raises(HTTPException) as exc:
        rotate_refresh(db, first)
    assert exc.value.status_code == 401
    with pytest.raises(HTTPException):
        validate_session(db, user, sid)
    assert validate_session(db, user, decode_token(other, "access")["sid"])
    assert db.scalar(select(func.count()).select_from(SecurityEvent).where(SecurityEvent.event_type=="refresh_reuse")) == 1
    assert db.scalar(select(func.count()).select_from(SecurityOutbox)) == 1

def test_password_reset_revocation_cannot_recreate_old_session(db):
    from services.account_security_service import create_session, rotate_refresh, revoke_all, validate_session
    from core.security import decode_token
    user=create_user(db)
    access, secret, _=create_session(db,user.id,0,"")
    revoke_all(db,user,"password_reset")
    db.commit()
    assert user.session_version==1
    with pytest.raises(HTTPException):
        rotate_refresh(db,secret)
    with pytest.raises(HTTPException):
        validate_session(db,user,decode_token(access,"access")["sid"])
    with pytest.raises(HTTPException):
        create_session(db,user.id,0,"")
    assert create_session(db,user.id,1,"")[0]

def test_expired_session_and_cross_user_access_rejected(db):
    from services.account_security_service import create_session,validate_session,rotate_refresh,now_utc
    from core.security import decode_token
    from models.security_model import UserSession
    user,other=create_user(db),create_user(db)
    access,secret,expiry=create_session(db,user.id,0,"")
    assert timedelta(days=6, hours=23) < expiry-now_utc() <= timedelta(days=7)
    sid=decode_token(access,"access")["sid"]
    with pytest.raises(HTTPException):
        validate_session(db,other,sid)
    row=db.get(UserSession,uuid.UUID(sid));row.expires_at=now_utc()-timedelta(seconds=1);db.commit()
    with pytest.raises(HTTPException):
        validate_session(db,user,sid)
    with pytest.raises(HTTPException):
        rotate_refresh(db,secret)

def test_password_policy_keeps_approved_length_and_blocks_basic_weak_values():
    from core.password_policy import validate_new_password
    from pydantic import SecretStr, ValidationError
    from schemas.forgot_password_schema import ResetPasswordRequest
    assert validate_new_password(SecretStr("Zr7%t8vk")).get_secret_value()=="Zr7%t8vk"
    for value in ["short", "x"*129, "password123", "aaaaaaaa"]:
        with pytest.raises(ValueError):
            validate_new_password(SecretStr(value))
        with pytest.raises(ValidationError):
            ResetPasswordRequest(email="sample@example.com",otp="123456",new_password=value,confirm_password=value)

def test_cookie_origin_guard_and_cookie_flags(db, monkeypatch):
    # Set only a disposable URL before importing the router/database module.
    monkeypatch.setenv("DATABASE_URL","sqlite://")
    from core.config import settings
    from routers.browser_session_router import check_origin,cookie_response
    from starlette.requests import Request
    from starlette.responses import Response
    from services.account_security_service import now_utc
    def req(origin):
        return Request({"type":"http","headers":[(b"origin",origin.encode())]})
    monkeypatch.setattr(settings,"security_browser_sessions_enabled",True)
    monkeypatch.setattr(settings,"security_cookie_secure",True)
    monkeypatch.setattr(settings,"security_allowed_origins","https://docs.example.com")
    check_origin(req("https://docs.example.com"))
    for origin in ["https://evil.example.com","null",""]:
        with pytest.raises(HTTPException):
            check_origin(req(origin))
    response=Response()
    body=cookie_response(response,("access","synthetic-refresh",now_utc()+timedelta(days=7)))
    cookie=response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=lax" in cookie
    assert "Domain=" not in cookie and settings.security_cookie_path in cookie
    assert "synthetic-refresh" not in str(body)
    assert response.headers["cache-control"]=="no-store"

def test_outbox_delivery_and_retention(db,monkeypatch):
    monkeypatch.setenv("DATABASE_URL","sqlite://")
    from models.security_model import SecurityEvent,SecurityOutbox
    from services.account_security_service import event,now_utc
    from services import security_notification_worker as worker
    user=create_user(db)
    old=event(db,user.id,"password_reset",notify=True)
    old.created_at=now_utc()-timedelta(days=91)
    event(db,user.id,"password_changed",notify=True)
    db.commit()
    sent=[]
    monkeypatch.setattr(worker.EmailProvider,"send_security_alert",lambda *args:sent.append(args))
    result=worker.run_cycle(db)
    assert len(sent)==1 and sent[0][1]=="Password changed"
    assert result["expired_events"]==1
    assert db.scalar(select(func.count()).select_from(SecurityOutbox))==1


def test_locked_otp_query_refreshes_preloaded_record(db):
    from datetime import timedelta
    from models.otp_verification_model import VerificationOTP
    from repositories.verification_repository import VerificationRepository
    from services.account_security_service import now_utc
    user = create_user(db)
    row = VerificationOTP(user_id=user.id, channel="email", purpose="login_2fa", otp_hash="synthetic-test-hash", created_at=now_utc(), expires_at=now_utc()+timedelta(minutes=5), attempts=0)
    db.add(row)
    db.commit()
    challenge_id = row.id
    assert row.consumed_at is None
    # Bypass ORM synchronization to simulate a stale identity-map entry.
    from sqlalchemy import update
    db.execute(update(VerificationOTP).where(VerificationOTP.id==challenge_id).values(consumed_at=now_utc()).execution_options(synchronize_session=False))
    refreshed = VerificationRepository.get_by_id(db, challenge_id, "email", "login_2fa")
    assert refreshed.consumed_at is not None

def test_application_modules_compile():
    # Detect syntax errors in application modules even when the unit tests
    # do not import those modules. Do not import main or connect to a DB.
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    paths = [root / "main.py"]
    for directory in ("core", "controllers", "models", "providers", "repositories", "routers", "schemas", "services", "migrations"):
        paths.extend((root / directory).rglob("*.py"))
    for path in paths:
        compile(path.read_bytes(), str(path), "exec")


def test_password_change_schema_validates_optional_otp():
    from pydantic import ValidationError
    from schemas.user_schema import PasswordChange
    payload = {"current_password": "SampleCurrent2026!", "new_password": "SampleUnique2026!"}
    assert PasswordChange(**payload).otp is None
    assert PasswordChange(**payload, otp="123456").otp == "123456"
    for invalid in ("12345", "1234567", "abcdef", "123456\n"):
        with pytest.raises(ValidationError):
            PasswordChange(**payload, otp=invalid)


@pytest.fixture
def recovery(db, monkeypatch):
    from core.config import settings
    from core.security import hash_password
    from services import forgot_password_service as service
    from datetime import datetime, timezone
    monkeypatch.setattr(settings, "otp_hash_secret", "test-only-otp-secret-at-least-32-chars")
    monkeypatch.setattr(settings, "otp_expiry_seconds", 120)
    monkeypatch.setattr(settings, "otp_resend_cooldown_seconds", 17)
    monkeypatch.setattr(settings, "otp_max_attempts", 2)
    monkeypatch.setattr(settings, "otp_max_sends_per_hour", 3)
    monkeypatch.setattr(service, "email_configuration_issues", lambda: [])
    clock = [datetime.now(timezone.utc).replace(tzinfo=None)]
    monkeypatch.setattr(service, "now_utc", lambda: clock[0])
    user = create_user(db)
    user.password_hash = hash_password("SampleCurrent2026!")
    db.commit()
    sent = []
    monkeypatch.setattr(service.EmailProvider, "send_otp", lambda address, otp: sent.append(otp))
    return service.ForgotPasswordService, user, sent, clock


def test_recovery_configured_cooldown_quota_and_expiry(db, recovery):
    from models.password_reset_otp_model import PasswordResetOTP
    service, user, sent, clock = recovery
    response = service.send_otp(db, user.email)
    assert response["resend_cooldown_seconds"] == 17
    assert response["expires_in_seconds"] == 120
    assert response["max_attempts"] == 2
    assert response == service.send_otp(db, "unknown@example.com")
    assert response == service.send_otp(db, user.email)
    assert len(sent) == 1
    first = db.scalar(select(PasswordResetOTP))
    assert first.otp_hash != sent[0]
    assert first.expires_at - first.created_at == timedelta(seconds=120)
    for _ in range(3):
        clock[0] += timedelta(seconds=18)
        service.send_otp(db, user.email)
    assert len(sent) == 3
    assert first.consumed_at is not None
    clock[0] += timedelta(seconds=121)
    with pytest.raises(HTTPException):
        service.reset_password(db, user.email, sent[-1], "SampleNew2026!")
    db.expire_all()
    assert all(row.consumed_at is not None for row in db.scalars(select(PasswordResetOTP)))


def test_recovery_max_attempts_consumes_code(db, recovery):
    from models.password_reset_otp_model import PasswordResetOTP
    service, user, sent, _ = recovery
    service.send_otp(db, user.email)
    wrong = "000000" if sent[0] != "000000" else "111111"
    for _ in range(2):
        with pytest.raises(HTTPException):
            service.reset_password(db, user.email, wrong, "SampleNew2026!")
    row = db.scalar(select(PasswordResetOTP))
    assert row.attempts == 2 and row.consumed_at is not None
    with pytest.raises(HTTPException):
        service.reset_password(db, user.email, sent[0], "SampleNew2026!")


def test_recovery_delivery_failure_safe_generic_response(db, recovery, monkeypatch, caplog):
    from models.password_reset_otp_model import PasswordResetOTP
    from services import forgot_password_service as module
    service, user, sent, _ = recovery
    def fail(address, otp):
        sent.append(otp)
        raise RuntimeError("private provider diagnostic " + otp)
    monkeypatch.setattr(module.EmailProvider, "send_otp", fail)
    response = service.send_otp(db, user.email)
    assert response == service.send_otp(db, "unknown@example.com")
    assert db.scalar(select(PasswordResetOTP)).consumed_at is not None
    assert "OTP delivery failed" in caplog.text
    assert "private provider diagnostic" not in caplog.text
    assert user.email not in caplog.text
    service.send_otp(db, user.email)
    assert len(sent) == 1


def test_recovery_configuration_error_independent_of_account(db, recovery, monkeypatch):
    from services import forgot_password_service as module
    service, user, _, _ = recovery
    monkeypatch.setattr(module, "email_configuration_issues", lambda: ["EMAIL_PROVIDER"])
    for email in (user.email, "unknown@example.com"):
        with pytest.raises(HTTPException) as exc:
            service.send_otp(db, email)
        assert exc.value.status_code == 503


def test_shared_otp_send_limit_and_cooldown(db, recovery, monkeypatch):
    from services.verification_service import VerificationService
    from services import verification_service as module
    from models.otp_verification_model import VerificationOTP
    _, user, sent, clock = recovery
    monkeypatch.setattr(module, "utc_now", lambda: clock[0])
    first = VerificationService.send_otp(db, user.id, "email", "password_change")
    assert first["resend_cooldown_seconds"] == 17
    row = db.scalar(select(VerificationOTP))
    row.consumed_at = clock[0]
    db.commit()
    with pytest.raises(HTTPException) as exc:
        VerificationService.send_otp(db, user.id, "email", "password_change")
    assert exc.value.status_code == 429
    for _ in range(2):
        clock[0] += timedelta(seconds=18)
        VerificationService.send_otp(db, user.id, "email", "password_change")
    clock[0] += timedelta(seconds=18)
    with pytest.raises(HTTPException) as exc:
        VerificationService.send_otp(db, user.id, "email", "password_change")
    assert exc.value.status_code == 429 and len(sent) == 3


def test_unverified_email_blocks_session_creation_and_existing_session(db):
    from services.account_security_service import create_session, rotate_refresh, validate_session
    from core.security import decode_token
    user = create_user(db)
    access, secret, _ = create_session(db, user.id, 0, "")
    sid = decode_token(access, "access")["sid"]
    user.is_email_verified = False
    db.commit()
    for action in (
        lambda: create_session(db, user.id, 0, ""),
        lambda: rotate_refresh(db, secret),
        lambda: validate_session(db, user, sid),
    ):
        with pytest.raises(HTTPException) as exc:
            action()
        assert exc.value.status_code == 401


def test_unverified_email_blocks_login_and_legacy_refresh(db, monkeypatch):
    from services.auth_service import LoginService
    from services import auth_service
    from core.security import create_refresh_token
    user = create_user(db)
    user.is_email_verified = False
    db.commit()
    monkeypatch.setattr(auth_service, "verify_password", lambda *args: True)
    with pytest.raises(HTTPException) as exc:
        LoginService.login(db, user.email, "synthetic")
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        LoginService.refresh_access_token(db, create_refresh_token(str(user.id), 0))
    assert exc.value.status_code == 403


def test_repeated_login_failure_alert_threshold_and_cooldown(db, monkeypatch):
    from datetime import datetime
    from services import account_security_service as security
    from models.security_model import SecurityEvent, SecurityOutbox
    user = create_user(db)
    clock = [datetime(2026, 1, 1, 12)]
    monkeypatch.setattr(security, "now_utc", lambda: clock[0])
    def attempt():
        security.record_failed_login(db, user.id)
        db.commit()
    def alerts():
        return db.scalar(select(func.count()).select_from(SecurityEvent).where(
            SecurityEvent.user_id == user.id,
            SecurityEvent.event_type == "repeated_login_failures"))
    for _ in range(4):
        attempt()
    assert alerts() == 0
    attempt()
    assert alerts() == 1
    for _ in range(5):
        attempt()
    assert alerts() == 1
    clock[0] += timedelta(minutes=61)
    for _ in range(5):
        attempt()
    assert alerts() == 2
    assert db.scalar(select(func.count()).select_from(SecurityOutbox)) == 2


def test_failed_login_alerts_are_user_scoped_and_require_verified_email(db):
    from services.account_security_service import record_failed_login
    from models.security_model import SecurityEvent, SecurityOutbox
    first, second, unverified = create_user(db), create_user(db), create_user(db)
    unverified.is_email_verified = False
    db.commit()
    for user in (first, second):
        for _ in range(3):
            record_failed_login(db, user.id)
        db.commit()
    for _ in range(6):
        record_failed_login(db, unverified.id)
    db.commit()
    assert db.scalar(select(func.count()).select_from(SecurityOutbox)) == 0
    for _ in range(2):
        record_failed_login(db, first.id)
    db.commit()
    alert = db.scalar(select(SecurityEvent).where(
        SecurityEvent.event_type == "repeated_login_failures"))
    assert alert.user_id == first.id
    assert db.scalar(select(func.count()).select_from(SecurityOutbox)) == 1


@pytest.fixture
def organization_alert_context(db, monkeypatch):
    from core.config import settings
    from models.account_model import Account
    from models.user_model import User
    from models.user_role_model import UserRole
    monkeypatch.setattr(settings, "organization_security_alerts_enabled", True)
    a, b = Account(name="Organization A"), Account(name="Organization B")
    db.add_all([a, b])
    db.flush()
    admin_role = UserRole(name="admin", is_system_role=True)
    member_role = UserRole(name="user", is_system_role=True)
    custom_role = UserRole(name="admin", is_system_role=False, account_id=a.account_id)
    db.add_all([admin_role, member_role, custom_role])
    db.flush()
    def member(account, role, **flags):
        values = dict(is_active=True, is_email_verified=True, is_deleted=False)
        values.update(flags)
        row = User(account_id=account.account_id, user_role_id=role.id,
                   first_name="Test", last_name="Member", email=f"{uuid.uuid4()}@example.com",
                   password_hash="unused", **values)
        db.add(row)
        db.flush()
        return row
    actor = member(a, member_role)
    admin = member(a, admin_role)
    foreign = member(b, admin_role)
    member(a, admin_role, is_email_verified=False)
    member(a, admin_role, is_active=False)
    member(a, admin_role, is_deleted=True)
    member(a, custom_role)
    db.commit()
    return actor, admin, foreign, b, member_role


@pytest.mark.parametrize("kind", ["repeated_login_failures", "refresh_reuse"])
def test_organization_alert_recipient_and_cooldown(db, organization_alert_context, kind):
    from services.account_security_service import notify_organization_admins
    from models.security_model import SecurityEvent, SecurityOutbox
    actor, admin, _, _, _ = organization_alert_context
    notify_organization_admins(db, actor, kind)
    db.commit()
    notify_organization_admins(db, actor, kind)
    db.commit()
    rows = db.scalars(select(SecurityEvent)).all()
    assert len(rows) == 1
    assert rows[0].user_id == admin.id
    assert rows[0].event_type == "organization_" + kind
    assert rows[0].device_label == str(actor.account_id)
    assert db.scalar(select(func.count()).select_from(SecurityOutbox)) == 1


@pytest.mark.parametrize("change", ["organization", "role", "verification", "inactive", "deleted", "account_disabled"])
def test_organization_alert_recipient_revalidation(db, monkeypatch, organization_alert_context, change):
    from services.account_security_service import notify_organization_admins
    from services import security_notification_worker as worker
    actor, admin, _, other, member_role = organization_alert_context
    notify_organization_admins(db, actor, "refresh_reuse")
    db.commit()
    if change == "organization":
        admin.account_id = other.account_id
    elif change == "role":
        admin.user_role_id = member_role.id
    elif change == "verification":
        admin.is_email_verified = False
    elif change == "inactive":
        admin.is_active = False
    elif change == "deleted":
        admin.is_deleted = True
    else:
        admin.account.is_active = False
    db.commit()
    calls = []
    monkeypatch.setattr(worker.EmailProvider, "send_security_alert", lambda *args: calls.append(args))
    result = worker.run_cycle(db)
    assert result["skipped"] == 1
    assert calls == []


def test_organization_alert_delivery(db, monkeypatch, organization_alert_context):
    from services.account_security_service import notify_organization_admins
    from services import security_notification_worker as worker
    actor, admin, _, _, _ = organization_alert_context
    notify_organization_admins(db, actor, "refresh_reuse")
    db.commit()
    calls = []
    monkeypatch.setattr(worker.EmailProvider, "send_security_alert", lambda *args: calls.append(args))
    assert worker.run_cycle(db)["sent"] == 1
    assert len(calls) == 1
    assert calls[0][0] == admin.email
    assert actor.email not in str(calls)
    assert worker.run_cycle(db)["sent"] == 0


def test_security_admin_lookup(db, organization_alert_context):
    from routers.internal_reminder_router import security_admins
    actor, admin, foreign, other, _ = organization_alert_context
    assert security_admins(actor.account_id, db)["items"] == [
        {"account_id": str(actor.account_id), "user_id": str(admin.id), "email": admin.email}]
    assert security_admins(other.account_id, db)["items"] == [
        {"account_id": str(other.account_id), "user_id": str(foreign.id), "email": foreign.email}]


def test_email_recovery_requires_password_and_active_user(db, monkeypatch):
    from core.security import hash_password
    from services import email_verification_recovery as recovery
    from unittest.mock import Mock
    user = create_user(db)
    user.password_hash = hash_password("SyntheticRecovery2026!")
    user.is_email_verified = False
    db.commit()
    send = Mock(return_value={"message": "Code sent"})
    monkeypatch.setattr(recovery.VerificationService, "send_otp", send)
    with pytest.raises(HTTPException) as exc:
        recovery.recover_email(db, user.email, "wrong")
    assert exc.value.status_code == 401
    send.assert_not_called()
    result = recovery.recover_email(db, user.email, "SyntheticRecovery2026!")
    assert result == {"message": "Code sent", "next_step": "email_verification"}
    send.assert_called_once()
    user.is_active = False
    db.commit()
    with pytest.raises(HTTPException) as exc:
        recovery.recover_email(db, user.email, "SyntheticRecovery2026!")
    assert exc.value.status_code == 403
    assert send.call_count == 1


def test_email_recovery_otp_does_not_create_session(db, monkeypatch):
    from core.security import hash_password
    from services import email_verification_recovery as recovery
    from models.security_model import UserSession
    from unittest.mock import Mock
    user = create_user(db)
    user.password_hash = hash_password("SyntheticRecovery2026!")
    user.is_email_verified = False
    db.commit()
    verify = Mock()
    monkeypatch.setattr(recovery.VerificationService, "verify_otp", verify)
    result = recovery.recover_email(db, user.email, "SyntheticRecovery2026!", "123456")
    assert result["next_step"] == "sign_in"
    assert set(result) == {"next_step", "message"}
    verify.assert_called_once_with(db, user.id, "email", "123456", purpose="email_verification")
    assert db.scalar(select(func.count()).select_from(UserSession)) == 0


@pytest.mark.parametrize("pending,active,deleted,admin,expected", [
    (True, False, False, True, True),
    (True, False, False, False, False),
    (False, False, False, True, False),
    (True, False, True, True, False),
    (True, True, False, False, True),
])
def test_email_verification_organization_activation(db, monkeypatch, pending, active, deleted, admin, expected):
    from models.account_model import Account
    from models.otp_verification_model import VerificationOTP
    from services.verification_service import VerificationService, utc_now
    from core.config import settings
    monkeypatch.setattr(settings, "otp_hash_secret", "synthetic-verification-test-only-secret")
    user = create_user(db)
    from models.user_role_model import UserRole
    if admin:
        db.get(UserRole, user.user_role_id).name = "admin"
    account = Account(name="Synthetic organization", is_email_verified=True,
                      registration_pending=pending, is_active=active, is_deleted=deleted)
    db.add(account)
    db.flush()
    user.account_id = account.account_id
    user.is_email_verified = False
    now = utc_now()
    db.add(VerificationOTP(user_id=user.id, channel="email", purpose="email_verification",
        otp_hash=VerificationService._hash_otp(user.id, "email", "123456", "email_verification"),
        created_at=now, expires_at=now+timedelta(minutes=5), attempts=0))
    db.commit()
    if expected:
        VerificationService.verify_otp(db, user.id, "email", "123456")
    else:
        with pytest.raises(HTTPException) as exc:
            VerificationService.verify_otp(db, user.id, "email", "123456")
        assert exc.value.status_code == 403
        db.rollback()
    db.refresh(user)
    assert user.is_email_verified is expected
    record = db.scalar(select(VerificationOTP).where(VerificationOTP.user_id == user.id))
    assert (record.consumed_at is not None) is expected
    db.refresh(account)
    assert account.is_active is expected
    if expected and pending and not active and not deleted:
        assert not account.registration_pending


def test_email_recovery_rejects_suspended_organization(db, monkeypatch):
    from models.account_model import Account
    from core.security import hash_password
    from services import email_verification_recovery as recovery
    from unittest.mock import Mock
    user = create_user(db)
    account = Account(name="Suspended test organization", is_active=False,
                      registration_pending=False, is_email_verified=True)
    db.add(account)
    db.flush()
    user.account_id = account.account_id
    user.is_email_verified = False
    user.password_hash = hash_password("SyntheticRecovery2026!")
    db.commit()
    send = Mock()
    monkeypatch.setattr(recovery.VerificationService, "send_otp", send)
    with pytest.raises(HTTPException) as exc:
        recovery.recover_email(db, user.email, "SyntheticRecovery2026!")
    assert exc.value.status_code == 403
    send.assert_not_called()


def test_email_recovery_http_contract(db, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from slowapi import _rate_limit_exceeded_handler
    from slowapi.errors import RateLimitExceeded
    from core.limiter import limiter
    from routers import verification_router as routes
    from unittest.mock import Mock
    app = FastAPI()
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
    app.include_router(routes.router)
    app.dependency_overrides[routes.get_db] = lambda: db
    recovery = Mock(return_value={"next_step": "email_verification", "message": "Code sent"})
    monkeypatch.setattr(routes, "recover_email", recovery)
    # Isolate this contract test from global limiter state.
    monkeypatch.setattr(limiter, "enabled", False)
    with TestClient(app) as client:
        url = "/api/users/verification/recover"
        payload = {"email": "sample@example.com", "password": "SyntheticRecovery2026!"}
        response = client.post(url, json=payload)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert "set-cookie" not in response.headers
        assert response.json() == {"next_step": "email_verification", "message": "Code sent"}
        recovery.assert_called_once_with(db, payload["email"], payload["password"], None)
        for invalid in ({"email": "invalid"}, {"password": ""}, {"otp": "12345"}, {"otp": "abcdef"}):
            assert client.post(url, json={**payload, **invalid}).status_code == 422
        assert recovery.call_count == 1
        recovery.side_effect = HTTPException(401, "Invalid email or password")
        assert client.post(url, json=payload).status_code == 401
        assert recovery.call_count == 2


def test_security_admin_lookup_http_authentication_and_tenant_scope(db, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from routers import internal_reminder_router as routes
    from models.account_model import Account
    from models.user_role_model import UserRole
    from models.user_model import User
    secret = "synthetic-service-test-credential-only"
    monkeypatch.setattr(routes.settings, "voicedocs_reminder_service_token", secret)
    monkeypatch.setattr(routes.settings, "organization_security_alerts_enabled", True)
    first = Account(name="First test organization")
    second = Account(name="Second test organization")
    role = UserRole(name="admin", is_system_role=True)
    db.add_all([first, second, role])
    db.flush()
    def admin(account, email, verified=True):
        row = User(account_id=account.account_id, first_name="Test", last_name="Admin",
                   email=email, password_hash="unused", user_role_id=role.id,
                   is_active=True, is_email_verified=verified)
        db.add(row)
        return row
    allowed = admin(first, "allowed@example.com")
    admin(first, "unverified@example.com", False)
    admin(second, "other@example.com")
    db.commit()
    account_id, user_id = str(first.account_id), str(allowed.id)
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.get_db] = lambda: db
    # The HTTP client runs in a separate thread; use a precomputed result
    # only for the transport checks. Query eligibility on the fixture thread.
    result = routes.security_admins(first.account_id, db)
    assert result == {"items": [{"account_id": account_id, "user_id": user_id,
                                  "email": "allowed@example.com"}]}
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool
    from models.base import Base
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    def isolated_db():
        with Session(engine) as session:
            yield session
    app.dependency_overrides[routes.get_db] = isolated_db
    try:
        with TestClient(app) as client:
            url = "/api/internal/voicedocs/security-admins"
            params = {"account_id": account_id}
            headers = {"Authorization": "Bearer " + secret}
            assert client.get(url, params=params).status_code == 401
            assert client.get(url, params=params, headers={"Authorization": "Bearer wrong"}).status_code == 401
            assert client.get(url, headers=headers).status_code == 422
            assert client.get(url, params=params, headers=headers).json() == {"items": []}
            monkeypatch.setattr(routes.settings, "organization_security_alerts_enabled", False)
            assert client.get(url, params=params, headers=headers).status_code == 503
    finally:
        engine.dispose()
