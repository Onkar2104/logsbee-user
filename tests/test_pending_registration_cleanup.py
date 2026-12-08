import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import Session

from models import register_all  # noqa: F401
from models.account_model import Account
from models.base import Base
from models.otp_verification_model import VerificationOTP
from models.user_model import User
from models.user_role_model import UserRole
from services.pending_registration_cleanup import expire_pending_registration


def make_database():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return engine


def make_pending_registration(db, *, verified=False):
    now = datetime.now(timezone.utc)
    account = Account(
        name="Example Legal", normalized_name="example legal", is_active=False,
        registration_status="pending", registration_expires_at=now - timedelta(seconds=1),
    )
    role = UserRole(name="admin", is_system_role=True)
    db.add_all([account, role])
    db.flush()
    admin = User(
        account_id=account.account_id, first_name="Sample", last_name="Admin",
        email=f"{uuid.uuid4()}@example.invalid", password_hash="test-only",
        user_role_id=role.id, is_active=False, is_email_verified=verified,
    )
    db.add(admin)
    db.flush()
    otp = VerificationOTP(
        user_id=admin.id, channel="email", purpose="email_verification",
        otp_hash="0" * 64, created_at=now - timedelta(minutes=1),
        expires_at=now + timedelta(minutes=5), attempts=0,
    )
    db.add(otp)
    db.flush()
    return account, admin, otp, now


def test_expiration_archives_pending_admin_and_invalidates_only_verification_otp():
    engine = make_database()
    try:
        with Session(engine) as db:
            account, admin, otp, now = make_pending_registration(db)
            original_account_id, original_user_id = account.account_id, admin.id
            result = expire_pending_registration(db, account, now)
            db.flush()

            assert result == {"expired": 1, "conflicts": 0}
            assert db.get(Account, original_account_id).is_deleted is True
            assert db.get(Account, original_account_id).normalized_name is None
            archived_admin = db.get(User, original_user_id)
            assert archived_admin.is_deleted is True
            assert archived_admin.email.endswith("@invalid.docsbee")
            assert db.scalar(select(func.count()).select_from(VerificationOTP).where(VerificationOTP.id == otp.id)) == 0
            assert db.scalar(select(func.count()).select_from(Account)) == 1
            assert db.scalar(select(func.count()).select_from(User)) == 1
    finally:
        engine.dispose()


def test_expiration_preserves_a_registration_with_a_verified_member():
    engine = make_database()
    try:
        with Session(engine) as db:
            account, admin, _, now = make_pending_registration(db, verified=True)
            result = expire_pending_registration(db, account, now)
            db.flush()

            assert result == {"expired": 0, "conflicts": 1}
            assert account.is_deleted is False
            assert account.normalized_name == "example legal"
            assert admin.is_deleted is False
            assert admin.email.endswith("@example.invalid")
    finally:
        engine.dispose()
