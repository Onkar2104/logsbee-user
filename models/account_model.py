import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Boolean, DateTime, Index, Integer, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = (
        Index("uq_accounts_normalized_name", "normalized_name", unique=True),
        Index("ix_accounts_registration_expiration", "registration_status", "registration_expires_at"),
        Index("ix_accounts_registration_reminder", "registration_status", "registration_expires_at", "registration_reminder_status", "registration_reminder_next_attempt_at"),
    )

    account_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True, native_uuid=False),
        primary_key=True,
        default=uuid.uuid4,
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    normalized_name: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    registration_expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    registration_status: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    registration_expired_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    registration_reminder_status: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    registration_reminder_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    registration_reminder_sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    registration_reminder_next_attempt_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    registration_reminder_last_error: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    address: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False
    )
    # Audit actor id; deliberately no FK to users to avoid a circular
    # accounts <-> users table dependency during initial schema creation.
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True, native_uuid=False), nullable=True
    )
    updated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), onupdate=utc_now, nullable=True
    )
    deleted_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    users = relationship("User", back_populates="account")
    roles = relationship("UserRole", back_populates="account")
