"""Consume a purpose-bound OTP in the sensitive mutation transaction."""
import hmac
from fastapi import HTTPException
from sqlalchemy import select
from core.config import settings
from models.otp_verification_model import VerificationOTP
from services.account_security_service import now_utc
from services.verification_service import VerificationService

def consume_code(db, user, purpose, otp):
    if not otp:
        raise HTTPException(400, "Request an email verification code first")
    row = db.scalar(select(VerificationOTP).where(VerificationOTP.user_id == user.id, VerificationOTP.channel == "email", VerificationOTP.purpose == purpose, VerificationOTP.consumed_at.is_(None)).order_by(VerificationOTP.created_at.desc()).limit(1).execution_options(populate_existing=True).with_for_update())
    now = now_utc()
    if row and (row.expires_at <= now or row.attempts >= settings.otp_max_attempts):
        row.consumed_at = now
        db.commit()
        raise HTTPException(400, "Invalid or expired verification code")
    if not row:
        raise HTTPException(400, "Invalid or expired verification code")
    expected = VerificationService._hash_otp(user.id, "email", otp, purpose)
    if not hmac.compare_digest(expected, row.otp_hash):
        row.attempts += 1
        if row.attempts >= settings.otp_max_attempts:
            row.consumed_at = now
        db.commit()
        raise HTTPException(400, "Invalid or expired verification code")
    row.consumed_at = now
