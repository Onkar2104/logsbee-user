from core.password_policy import validate_new_password
import secrets
import uuid
from typing import Literal
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, Request, Query
from pydantic import BaseModel, Field, SecretStr, field_validator
from sqlalchemy import select, func, or_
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
from core.config import settings
from services.email_delivery_router import send_identity_otp
from routers.employee_router import require_admin

from core.openapi_responses import api_responses
from schemas import response_schema as contracts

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
    _validate_password = field_validator('password')(validate_new_password)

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

class EmployeeInvitationOtpResponse(BaseModel):
    invitation_id: uuid.UUID
    expires_in: int
    resend_after: int


def issue(db, item, action):
    stamp = now()
    otp = f"{secrets.randbelow(1000000):06d}"
    item.otp_hash = hash_password(otp)
    item.sent_at = stamp
    item.expires_at = stamp + timedelta(minutes=5)
    item.attempts = 0
    try:
        db.flush()
        invitation_id = item.id
        recipient = item.email
        expires_at = item.expires_at
        audit(db, item.account_id, item.invited_by, None, action, {'invitation_id': str(item.id), 'role_id': str(item.role_id)})
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Invitation already exists.")
    try:
        send_identity_otp(
            recipient if settings.email_delivery_mode == "external" else item.email,
            otp, "employee_invitation_otp",
            f"{invitation_id}:{stamp.isoformat(timespec='microseconds')}",
            stamp, expires_at,
        )
    except Exception:
        raise HTTPException(503, "Email delivery failed. Retry after 60 seconds.")
    return {"invitation_id": invitation_id, "expires_in": 300, "resend_after": 60}

@router.post("", response_model=EmployeeInvitationOtpResponse, summary="Invite an employee by email",
    responses=api_responses(400, 401, 403, 409, 422, 503),
)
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

@router.post("/{invitation_id}/resend", response_model=EmployeeInvitationOtpResponse, summary="Resend an employee invitation code",
    responses=api_responses(400, 401, 403, 404, 409, 422, 429, 503),
)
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
    return issue(db, item, 'employee_invitation_reissued')

@router.post("/verify",
    responses=api_responses(400, 409, 422, success=contracts.MessageResponse),
)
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


@router.get("",
    responses=api_responses(401, 403, 422, success=contracts.PaginatedResponse[contracts.InvitationResponse]),
)
def list_invitations(page: int = Query(1, ge=1),
                     page_size: int = Query(10, ge=1, le=100),
                     search: str = Query("", max_length=255),
                     status: Literal["all", "pending", "expired", "accepted"] = "all",
                     db: Session = Depends(get_db), admin=Depends(require_admin)):
    stamp = now()
    q = select(EmployeeInvitation).where(EmployeeInvitation.account_id == admin.account_id)
    if status == "accepted":
        q = q.where(EmployeeInvitation.consumed_at.is_not(None))
    elif status == "pending":
        q = q.where(EmployeeInvitation.consumed_at.is_(None),
                    EmployeeInvitation.expires_at > stamp, EmployeeInvitation.attempts < 5)
    elif status == "expired":
        q = q.where(EmployeeInvitation.consumed_at.is_(None),
                    or_(EmployeeInvitation.expires_at <= stamp, EmployeeInvitation.attempts >= 5))
    if search.strip():
        term = search.strip()
        q = q.where(or_(EmployeeInvitation.email.contains(term, autoescape=True),
                        EmployeeInvitation.first_name.contains(term, autoescape=True),
                        EmployeeInvitation.last_name.contains(term, autoescape=True)))
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    rows = db.scalars(q.order_by(EmployeeInvitation.sent_at.desc(), EmployeeInvitation.id)
                      .offset((page-1)*page_size).limit(page_size)).all()
    return {"items": [{
        "id": row.id, "email": row.email, "first_name": row.first_name,
        "last_name": row.last_name, "role_id": row.role_id,
        "status": "accepted" if row.consumed_at else (
            "expired" if row.expires_at <= stamp or row.attempts >= 5 else "pending"),
        "sent_at": row.sent_at.isoformat() + "Z",
        "expires_at": row.expires_at.isoformat() + "Z",
        "resend_after": max(0, 60 - int((stamp-row.sent_at).total_seconds()))
    } for row in rows], "pagination": {
        "page": page, "page_size": page_size, "total_records": total,
        "total_pages": (total+page_size-1)//page_size,
        "has_next": page*page_size < total, "has_previous": page > 1}}

@router.delete("/{invitation_id}",
    responses=api_responses(401, 403, 404, 409, 422, success=contracts.InvitationCancelledResponse),
)
def cancel_invitation(invitation_id: uuid.UUID, db: Session = Depends(get_db),
                      admin=Depends(require_admin)):
    item = db.scalar(select(EmployeeInvitation).where(
        EmployeeInvitation.id == invitation_id,
        EmployeeInvitation.account_id == admin.account_id).with_for_update())
    if not item:
        raise HTTPException(404, "Invitation not found.")
    if item.consumed_at:
        raise HTTPException(409, "Accepted invitations cannot be cancelled.")
    audit(db, admin.account_id, admin.id, None, "employee_invitation_cancelled",
          {"invitation_id": str(item.id), "role_id": str(item.role_id)})
    db.delete(item)
    db.commit()
    return {"cancelled": True}
