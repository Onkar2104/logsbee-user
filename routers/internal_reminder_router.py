"""Read-only identity lookup for the VoiceDocs reminder worker."""
import hmac
from uuid import UUID
from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import select, func, or_
from sqlalchemy.orm import Session
from core.config import settings
from core.database import get_db
from models.account_model import Account
from models.user_model import User
from models.user_role_model import UserRole

router = APIRouter(prefix="/api/internal/voicedocs", include_in_schema=False)


def require_service(authorization: str = Header(default="")):
    secret = settings.voicedocs_reminder_service_token
    if len(secret) < 32:
        raise HTTPException(503, "Reminder service authentication is not configured.")
    if not hmac.compare_digest(authorization.encode(), ("Bearer " + secret).encode()):
        raise HTTPException(401, "Invalid service credentials.")


@router.get("/reminder-admins", dependencies=[Depends(require_service)])
def reminder_admins(account_id: UUID | None = None, db: Session = Depends(get_db)):
    query = select(Account.account_id, User.id, Account.name).join(
        User, User.account_id == Account.account_id
    ).join(UserRole, UserRole.id == User.user_role_id).where(
        Account.is_active.is_(True), Account.is_deleted.is_(False),
        User.is_active.is_(True), User.is_deleted.is_(False),
        User.is_email_verified.is_(True), UserRole.is_system_role.is_(True),
        UserRole.is_deleted.is_(False), func.lower(UserRole.name) == "admin",
        or_(UserRole.account_id.is_(None), UserRole.account_id == Account.account_id),
    )
    if account_id is not None:
        query = query.where(Account.account_id == account_id)
    return {"items": [{"account_id": str(a), "user_id": str(u), "organization": n}
                      for a, u, n in db.execute(query)]}
