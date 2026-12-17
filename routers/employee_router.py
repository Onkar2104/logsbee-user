import uuid
import os
import json
from datetime import datetime, timezone
from urllib.request import Request, urlopen, HTTPRedirectHandler, build_opener
from urllib.error import HTTPError, URLError
from fastapi.security import HTTPAuthorizationCredentials
from core.auth_dependencies import security
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator
from models.user_role_model import UserRole
from models.employee_audit_model import EmployeeAudit, audit
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, func, or_
from sqlalchemy.orm import Session
from core.auth_dependencies import get_current_user
from core.database import get_db
from core.user_permissions import is_account_admin
from models.user_model import User
from schemas.user_schema import UserResponse

from core.openapi_responses import api_responses
from schemas import response_schema as contracts

router = APIRouter(prefix="/api/employees", tags=["Employees"])

def require_admin(user=Depends(get_current_user)):
    if not is_account_admin(user):
        raise HTTPException(403, "Organization administrator access required.")
    return user

@router.get("/",
    responses=api_responses(401, 403, 422, success=contracts.PaginatedResponse[contracts.EmployeeResponse]),
)
def list_employees(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
    search: str = Query("", max_length=255),
    status: Literal["all", "current", "deleted", "active", "inactive"] = "current",
    db: Session = Depends(get_db),
    admin=Depends(require_admin),
):
    query = select(User).where(User.account_id == admin.account_id)
    if status != "all":
        query = query.where(User.is_deleted.is_(status == "deleted"))
    if status in ("active", "inactive"):
        query = query.where(User.is_active.is_(status == "active"))
    if search.strip():
        term = search.strip()
        query = query.where(or_(User.first_name.contains(term, autoescape=True),
                                User.last_name.contains(term, autoescape=True),
                                User.email.contains(term, autoescape=True)))
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.scalars(query.order_by(User.created_at.desc(), User.id).offset((page-1)*page_size).limit(page_size)).all()
    return {"items": [{**UserResponse.model_validate(u).model_dump(),
                       "is_active": u.is_active, "role_name": u.user_role.name if u.user_role else None} for u in rows],
            "pagination": {"page": page, "page_size": page_size, "total_records": total,
                           "total_pages": (total+page_size-1)//page_size,
                           "has_next": page*page_size < total, "has_previous": page > 1}}

@router.get("/activity",
    responses=api_responses(401, 403, 422, success=contracts.PaginatedResponse[contracts.EmployeeActivityResponse]),
)
def activity(page: int = Query(1, ge=1), page_size: int = Query(10, ge=1, le=100),
             db: Session = Depends(get_db), admin=Depends(require_admin)):
    q = db.query(EmployeeAudit).filter_by(account_id=admin.account_id)
    total = q.count()
    rows = q.order_by(EmployeeAudit.created_at.desc(), EmployeeAudit.id.desc()).offset((page-1)*page_size).limit(page_size).all()
    return {"items": [{"id": r.id, "actor_id": r.actor_id, "employee_id": r.employee_id,
                       "action": r.action, "details": r.details,
                       "created_at": r.created_at.isoformat() + "Z"} for r in rows],
            "pagination": {"page": page, "page_size": page_size, "total_records": total,
                           "total_pages": (total+page_size-1)//page_size, "has_next": page*page_size<total, "has_previous": page>1}}

@router.get("/{employee_id}",
    responses=api_responses(401, 403, 404, 422, success=contracts.EmployeeResponse),
)
def employee_details(employee_id: uuid.UUID, db: Session = Depends(get_db), admin=Depends(require_admin)):
    user = db.scalar(select(User).where(User.id == employee_id, User.account_id == admin.account_id))
    if user is None:
        raise HTTPException(404, "Employee not found.")
    return {**UserResponse.model_validate(user).model_dump(),
            "is_active": user.is_active, "role_name": user.user_role.name if user.user_role else None}


def change_status(db, admin, employee_id, active):
    user = db.scalar(select(User).where(User.id == employee_id, User.account_id == admin.account_id).with_for_update())
    if user is None or user.is_deleted:
        raise HTTPException(404, "Employee not found.")
    if user.id == admin.id or (user.user_role and user.user_role.is_system_role and user.user_role.name.strip().lower() in {'admin', 'super admin'}):
        raise HTTPException(403, "Administrator accounts are protected.")
    if user.is_active != active:
        user.is_active = active
        user.session_version += 1
        user.updated_by = admin.id
        audit(db, admin.account_id, admin.id, user.id, 'employee_activated' if active else 'employee_deactivated', {})
        db.commit()
    return {"id": user.id, "is_active": user.is_active}

@router.post("/{employee_id}/deactivate",
    responses=api_responses(401, 403, 404, 422, success=contracts.EmployeeStatusResponse),
)
def deactivate(employee_id: uuid.UUID, db: Session = Depends(get_db), admin=Depends(require_admin)):
    return change_status(db, admin, employee_id, False)

@router.post("/{employee_id}/activate",
    responses=api_responses(401, 403, 404, 422, success=contracts.EmployeeStatusResponse),
)
def activate(employee_id: uuid.UUID, db: Session = Depends(get_db), admin=Depends(require_admin)):
    return change_status(db, admin, employee_id, True)


class EmployeeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    last_name: str | None = Field(default=None, min_length=1, max_length=100)
    contact: str | None = Field(default=None, max_length=20)
    country: str | None = Field(default=None, max_length=100)
    state: str | None = Field(default=None, max_length=100)
    zip_code: str | None = Field(default=None, max_length=20)
    address: str | None = Field(default=None, max_length=2000)
    user_role_id: uuid.UUID | None = None

    @field_validator("first_name", "last_name")
    @classmethod
    def validate_name(cls, value):
        if value is None or not value.strip():
            raise ValueError("Name cannot be empty.")
        return value.strip()

@router.patch("/{employee_id}",
    responses=api_responses(400, 401, 403, 404, 422, success=contracts.EmployeeResponse),
)
def update_employee(employee_id: uuid.UUID, data: EmployeeUpdate,
                    db: Session = Depends(get_db), admin=Depends(require_admin)):
    user = db.scalar(select(User).where(User.id == employee_id,
                     User.account_id == admin.account_id).with_for_update())
    if not user or user.is_deleted:
        raise HTTPException(404, "Employee not found.")
    changes = data.model_dump(exclude_unset=True)
    if "user_role_id" in changes:
        role_id = changes.pop("user_role_id")
        if role_id != user.user_role_id:
            if user.id == admin.id or (user.user_role and user.user_role.is_system_role
                                       and user.user_role.name.strip().lower() in {"admin", "super admin"}):
                raise HTTPException(403, "Administrator role is protected.")
            role = db.get(UserRole, role_id) if role_id else None
            if not role or role.is_deleted or role.name.strip().lower() in {"admin", "super admin"} or not (
                (role.account_id == admin.account_id and not role.is_system_role) or
                (role.account_id is None and role.is_system_role and role.name.strip().lower() == "user")
            ):
                raise HTTPException(400, "Invalid employee role.")
            audit(db, admin.account_id, admin.id, user.id, 'employee_role_changed', {'previous_role_id': str(user.user_role_id), 'new_role_id': str(role.id)})
            user.user_role_id = role.id
            user.session_version += 1
    if "contact" in changes and changes["contact"] != user.contact:
        user.is_contact_verified = False
    changed_fields = sorted(field for field, value in changes.items() if getattr(user, field) != value)
    for field, value in changes.items():
        setattr(user, field, value)
    if changed_fields:
        audit(db, admin.account_id, admin.id, user.id, 'employee_profile_updated', {'fields': changed_fields})
    user.updated_by = admin.id
    db.commit()
    db.refresh(user)
    return {**UserResponse.model_validate(user).model_dump(),
            "is_active": user.is_active, "role_name": user.user_role.name if user.user_role else None}


@router.post("/{employee_id}/restore",
    responses=api_responses(401, 403, 404, 409, 422, success=contracts.EmployeeDeletionResponse),
)
def restore_employee(employee_id: uuid.UUID, db: Session = Depends(get_db), admin=Depends(require_admin)):
    user = db.scalar(select(User).where(User.id == employee_id,
                     User.account_id == admin.account_id).with_for_update())
    if not user:
        raise HTTPException(404, "Employee not found.")
    if user.user_role and user.user_role.is_system_role and user.user_role.name.strip().lower() in {"admin", "super admin"}:
        raise HTTPException(403, "Administrator accounts are protected.")
    if not user.is_deleted:
        raise HTTPException(409, "Employee is not deleted.")
    role = user.user_role
    if not role or role.is_deleted or not ((role.account_id == admin.account_id and not role.is_system_role) or
        (role.account_id is None and role.is_system_role and role.name.strip().lower() == "user")):
        raise HTTPException(409, "Employee role is no longer valid. Contact support before restoring.")
    user.is_deleted = False
    user.is_active = False
    user.deleted_at = None
    user.deleted_by = None
    user.deletion_reason = None
    user.session_version += 1
    user.updated_by = admin.id
    audit(db, admin.account_id, admin.id, user.id, "employee_restored", {"is_active": False})
    db.commit()
    return {"id": user.id, "is_deleted": False, "is_active": False}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None

@router.delete("/{employee_id}",
    responses=api_responses(401, 403, 404, 409, 422, 503, success=contracts.EmployeeDeletionResponse),
)
def delete_employee(employee_id: uuid.UUID, db: Session = Depends(get_db),
                    admin=Depends(require_admin),
                    credentials: HTTPAuthorizationCredentials = Depends(security)):
    # Explicit deployment opt-in until recovery and concurrency tests pass.
    base = os.environ.get("VOICEDOCS_INTERNAL_API_URL", "").rstrip("/")
    if os.environ.get("EMPLOYEE_DELETION_ENABLED", "").lower() != "true" or not base:
        raise HTTPException(409, "Employee deletion is not enabled.")
    user = db.scalar(select(User).where(User.id == employee_id,
                     User.account_id == admin.account_id).with_for_update())
    if not user:
        raise HTTPException(404, "Employee not found.")
    if user.id == admin.id or (user.user_role and user.user_role.is_system_role and user.user_role.name.strip().lower() in {'admin', 'super admin'}):
        raise HTTPException(403, "Administrator accounts are protected.")
    if user.is_deleted:
        return {"id": user.id, "is_deleted": True, "is_active": False}
    if user.is_active:
        raise HTTPException(409, "Deactivate employee first.")
    request = Request(f"{base}/employees/{employee_id}/deletion-authorization",
                      headers={"Authorization": f"Bearer {credentials.credentials}",
                               "Accept": "application/json"})
    try:
        with build_opener(NoRedirect()).open(request, timeout=10) as response:
            evidence = json.loads(response.read(16384))
    except HTTPError as exc:
        if exc.code == 409:
            raise HTTPException(409, "Prepare deletion and reassign all clients and cases first.")
        raise HTTPException(503, "Deletion authorization unavailable.")
    except (URLError, OSError, ValueError):
        raise HTTPException(503, "Deletion authorization unavailable.")
    if not isinstance(evidence, dict) or (
        evidence.get("account_id") != str(admin.account_id)
        or evidence.get("employee_id") != str(employee_id)
        or evidence.get("actor_id") != str(admin.id)
        or evidence.get("assignments_blocked") is not True
        or evidence.get("assigned_clients") != 0
        or evidence.get("assigned_cases") != 0
    ):
        raise HTTPException(409, "Invalid deletion authorization.")
    user.is_deleted = True
    user.is_active = False
    user.deleted_at = datetime.now(timezone.utc)
    user.deleted_by = admin.id
    user.updated_by = admin.id
    user.deletion_reason = "Organization administrator requested deletion"
    user.session_version += 1
    audit(db, admin.account_id, admin.id, user.id, "employee_deleted", {})
    db.commit()
    return {"id": user.id, "is_deleted": True, "is_active": False}
