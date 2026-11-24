import secrets
import uuid
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from core.database import get_db
from core.limiter import limiter
from core.security import hash_password, verify_password
from core.user_permissions import is_account_admin
from models.employee_invitation_model import EmployeeInvitation
from models.employee_audit_model import audit
from models.user_model import User
from models.user_role_model import UserRole
from providers.email_provider import EmailProvider
from routers.employee_router import require_admin

router = APIRouter(prefix="/api/employees/invite", tags=["Employee invitations"])

class Invite(BaseModel):
    email: str = Field(min_length=3, max_length=255, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    role_id: uuid.UUID

class Accept(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    otp: str = Field(pattern=r"^[0-9]{6}$")
    password: SecretStr = Field(min_length=8, max_length=128)

def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)

def allowed_role(db, role_id, account_id):
    role = db.get(UserRole, role_id)
    if not role or role.is_deleted or role.name.strip().lower() in {"admin", "super admin"} or not (
        (role.account_id == account_id and not role.is_system_role) or
        (role.account_id is None and role.is_system_role and role.name.strip().lower() == "user")
    ):
        raise HTTPException(400, "Invalid employee role.")
    return role

def issue(db, item, action):
    stamp = now()
    otp = f"{secrets.randbelow(1000000):06d}"
    item.otp_hash = hash_password(otp)
    item.sent_at = stamp
    item.expires_at = stamp + timedelta(minutes=5)
    item.attempts = 0
    try:
        db.flush()
        audit(db, item.account_id, item.invited_by, None, action, {'invitation_id': str(item.id), 'role_id': str(item.role_id)})
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Invitation already exists.")
    try:
        EmailProvider.send_otp(item.email, otp)
    except Exception:
        raise HTTPException(503, "Email delivery failed. Retry after 60 seconds.")
    return {"invitation_id": item.id, "expires_in": 300, "resend_after": 60}

@router.post("")
@limiter.limit("10/hour")
def invite(request: Request, data: Invite, db: Session = Depends(get_db), admin=Depends(require_admin)):
    email = data.email.strip().lower()
    allowed_role(db, data.role_id, admin.account_id)
    if db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(409, "Email already registered.")
    existing = db.scalar(select(EmployeeInvitation).where(EmployeeInvitation.email == email).with_for_update())
    if existing:
        raise HTTPException(409, "Invitation already exists. Use resend.")
    item = EmployeeInvitation(account_id=admin.account_id, role_id=data.role_id, invited_by=admin.id,
                              email=email, first_name=data.first_name.strip(), last_name=data.last_name.strip())
    db.add(item)
    return issue(db, item, 'employee_invitation_created')

@router.post("/{invitation_id}/resend")
@limiter.limit("3/minute")
def resend(request: Request, invitation_id: uuid.UUID, db: Session = Depends(get_db), admin=Depends(require_admin)):
    item = db.scalar(select(EmployeeInvitation).where(EmployeeInvitation.id == invitation_id,
                     EmployeeInvitation.account_id == admin.account_id).with_for_update())
    if not item or item.consumed_at:
        raise HTTPException(404, "Invitation not found.")
    if now() < item.sent_at + timedelta(seconds=60):
        raise HTTPException(429, "Wait 60 seconds before resending.")
    allowed_role(db, item.role_id, item.account_id)
    item.invited_by = admin.id
    return issue(db, item)

@router.post("/verify")
@limiter.limit("5/minute")
def accept(request: Request, data: Accept, db: Session = Depends(get_db)):
    item = db.scalar(select(EmployeeInvitation).where(EmployeeInvitation.email == data.email.strip().lower()).with_for_update())
    if not item or item.consumed_at or item.expires_at <= now() or item.attempts >= 5:
        raise HTTPException(400, "Invalid or expired invitation.")
    if not verify_password(data.otp, item.otp_hash):
        item.attempts += 1
        db.commit()
        raise HTTPException(400, "Invalid or expired invitation.")
    inviter = db.get(User, item.invited_by)
    if not inviter or not inviter.is_active or not is_account_admin(inviter) or inviter.account_id != item.account_id:
        raise HTTPException(400, "Invitation no longer valid.")
    allowed_role(db, item.role_id, item.account_id)
    user = User(account_id=item.account_id, user_role_id=item.role_id, created_by=item.invited_by,
                first_name=item.first_name, last_name=item.last_name, email=item.email,
                password_hash=hash_password(data.password.get_secret_value()), is_email_verified=True)
    db.add(user)
    item.consumed_at = now()
    try:
        db.flush()
        audit(db, item.account_id, user.id, user.id, 'employee_invitation_accepted', {'invitation_id': str(item.id), 'invited_by': str(item.invited_by)})
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Unable to accept invitation.")
    return {"message": "Employee account created. You can now sign in."}
