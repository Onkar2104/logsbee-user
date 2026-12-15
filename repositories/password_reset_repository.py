from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from models.password_reset_otp_model import PasswordResetOTP


class PasswordResetRepository:

    @staticmethod
    def get_issuance_window(
        db: Session, user_id: UUID, cutoff: datetime, limit: int
    ) -> tuple[datetime | None, int]:
        # The newest rows give both the cooldown and quota under the user lock.
        created_at = PasswordResetOTP.created_at
        statement = (
            select(created_at, (created_at >= cutoff).label("within_window"))
            .where(PasswordResetOTP.user_id == user_id)
            .order_by(created_at.desc())
            .limit(limit)
            .with_for_update()
        )
        rows = db.execute(statement).all()
        return (rows[0].created_at if rows else None), sum(row.within_window for row in rows)

    @staticmethod
    def invalidate_pending(db: Session, user_id):
        statement = (
            update(PasswordResetOTP)
            .where(
                PasswordResetOTP.user_id == user_id,
                PasswordResetOTP.consumed_at.is_(None),
            )
            .values(consumed_at=datetime.now(timezone.utc).replace(tzinfo=None))
        )
        db.execute(statement)

    @staticmethod
    def create(db: Session, record: PasswordResetOTP):
        db.add(record)
        db.flush()
        return record

    @staticmethod
    def save(db: Session, record: PasswordResetOTP):
        db.add(record)
        db.commit()
        db.refresh(record)
        return record
