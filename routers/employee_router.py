import uuid
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, func, or_
from sqlalchemy.orm import Session
from core.auth_dependencies import get_current_user
from core.database import get_db
from core.user_permissions import is_account_admin
from models.user_model import User
from schemas.user_schema import UserResponse

router = APIRouter(prefix="/api/employees", tags=["Employees"])

def require_admin(user=Depends(get_current_user)):
    if not is_account_admin(user):
        raise HTTPException(403, "Organization administrator access required.")
    return user

@router.get("/")
def list_employees(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
    search: str = Query("", max_length=255),
    status: Literal["all", "current", "deleted"] = "current",
    db: Session = Depends(get_db),
    admin=Depends(require_admin),
):
    query = select(User).where(User.account_id == admin.account_id)
    if status != "all":
        query = query.where(User.is_deleted.is_(status == "deleted"))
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

@router.get("/{employee_id}")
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
    if user.id == admin.id or is_account_admin(user):
        raise HTTPException(403, "Administrator accounts are protected.")
    if user.is_active != active:
        user.is_active = active
        user.session_version += 1
        user.updated_by = admin.id
        db.commit()
    return {"id": user.id, "is_active": user.is_active}

@router.post("/{employee_id}/deactivate")
def deactivate(employee_id: uuid.UUID, db: Session = Depends(get_db), admin=Depends(require_admin)):
    return change_status(db, admin, employee_id, False)

@router.post("/{employee_id}/activate")
def activate(employee_id: uuid.UUID, db: Session = Depends(get_db), admin=Depends(require_admin)):
    return change_status(db, admin, employee_id, True)
