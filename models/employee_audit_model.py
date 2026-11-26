import uuid
from datetime import datetime, timezone
from sqlalchemy import Uuid, String, JSON, DateTime, Index
from sqlalchemy.orm import Mapped, mapped_column
from models.base import Base

class EmployeeAudit(Base):
    __tablename__ = "identity_employee_audit"
    __table_args__ = (Index("ix_identity_audit_account_time", "account_id", "created_at"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), nullable=False)
    actor_id: Mapped[uuid.UUID] = mapped_column(Uuid(native_uuid=False), nullable=False)
    employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(native_uuid=False), nullable=True)
    action: Mapped[str] = mapped_column(String(50), nullable=False)
    details: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=lambda: datetime.now(timezone.utc).replace(tzinfo=None), nullable=False)

def audit(db, account_id, actor_id, employee_id, action, details):
    db.add(EmployeeAudit(account_id=account_id, actor_id=actor_id, employee_id=employee_id, action=action, details=details))
