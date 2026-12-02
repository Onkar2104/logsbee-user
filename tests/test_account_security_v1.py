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
