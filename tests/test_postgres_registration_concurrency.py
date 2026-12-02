"""Opt-in PostgreSQL tests using only a disposable local schema."""
import os
import uuid
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from datetime import timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session
from fastapi import HTTPException


@pytest.fixture
def engine(monkeypatch):
    url = os.getenv("LOGSBEE_TEST_POSTGRESQL_FRESH_URL")
    if not url:
        pytest.skip("Local identity test database required")
    parsed = sa.make_url(url)
    assert parsed.drivername == "postgresql+psycopg"
    assert parsed.host == "127.0.0.1"
    assert parsed.database == "logsbee_test_identity_security"
    from models import register_all
    from models.base import Base
    from core.config import settings
    monkeypatch.setattr(settings, "otp_hash_secret", "synthetic-registration-test-only-secret")
    schema = "registration_test_" + uuid.uuid4().hex
    root = sa.create_engine(parsed)
    with root.begin() as conn:
        assert conn.scalar(sa.text("SELECT current_database()")) == parsed.database
        conn.execute(sa.schema.CreateSchema(schema))
    isolated = sa.create_engine(parsed, connect_args={"options": f"-c search_path={schema} -c lock_timeout=5000 -c statement_timeout=10000"})
    try:
        Base.metadata.create_all(isolated)
        yield isolated
    finally:
        isolated.dispose()
        with root.begin() as conn:
            conn.execute(sa.schema.DropSchema(schema, cascade=True))
        root.dispose()


def seed(engine):
    from models.account_model import Account
    from models.user_model import User
    from models.user_role_model import UserRole
    from models.otp_verification_model import VerificationOTP
    from services.verification_service import VerificationService, utc_now
    with Session(engine) as db:
        account = Account(name="Synthetic registration", is_active=False,
                          registration_pending=True, is_email_verified=True)
        role = UserRole(name="admin", is_system_role=True)
        db.add_all([account, role])
        db.flush()
        user = User(account_id=account.account_id, user_role_id=role.id,
                    first_name="Test", last_name="Admin", email="admin@example.invalid",
                    password_hash="synthetic", is_email_verified=False)
        db.add(user)
        db.flush()
        now = utc_now()
        db.add(VerificationOTP(user_id=user.id, channel="email", purpose="email_verification",
            otp_hash=VerificationService._hash_otp(user.id, "email", "123456", "email_verification"),
            created_at=now, expires_at=now+timedelta(minutes=5), attempts=0))
        ids = account.account_id, user.id
        db.commit()
        return ids


def verify(engine, user_id):
    from services.verification_service import VerificationService
    with Session(engine) as db:
        try:
            return VerificationService.verify_otp(db, user_id, "email", "123456")["message"]
        except HTTPException as exc:
            db.rollback()
            return exc.status_code


def test_simultaneous_registration_verification(engine):
    from models.account_model import Account
    from models.otp_verification_model import VerificationOTP
    account_id, user_id = seed(engine)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(verify, engine, user_id) for _ in range(2)]
        assert sorted(f.result(timeout=15) for f in results) == [
            "Already verified", "email verification successful"]
    with Session(engine) as db:
        account = db.get(Account, account_id)
        assert account.is_active and not account.registration_pending
        otp = db.scalar(sa.select(VerificationOTP))
        assert otp.consumed_at is not None


def test_suspension_commits_before_waiting_verification(engine):
    from models.account_model import Account
    from models.user_model import User
    from models.otp_verification_model import VerificationOTP
    account_id, user_id = seed(engine)
    started = Event()
    def attempt():
        started.set()
        return verify(engine, user_id)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with Session(engine) as db:
            account = db.scalar(sa.select(Account).where(Account.account_id == account_id).with_for_update())
            account.registration_pending = False
            account.is_active = False
            db.flush()
            future = pool.submit(attempt)
            assert started.wait(3)
            # Observe a real PostgreSQL lock wait before releasing the row.
            deadline = time.monotonic() + 3
            waiting = False
            with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as observer:
                while time.monotonic() < deadline:
                    waiting = observer.scalar(sa.text("""
                        SELECT EXISTS (SELECT 1 FROM pg_stat_activity
                        WHERE datname = current_database()
                          AND pid <> pg_backend_pid()
                          AND wait_event_type = 'Lock'
                          AND query ILIKE '%accounts%FOR UPDATE%'
                          AND :blocker = ANY(pg_blocking_pids(pid)))
                    """), {"blocker": db.scalar(sa.text("SELECT pg_backend_pid()"))})
                    if waiting:
                        break
                    time.sleep(0.02)
            assert waiting, "Verification did not reach the organization row lock"
            db.commit()
        assert future.result(timeout=15) == 403
    with Session(engine) as db:
        assert not db.get(Account, account_id).is_active
        assert not db.get(User, user_id).is_email_verified
        assert db.scalar(sa.select(VerificationOTP)).consumed_at is None
