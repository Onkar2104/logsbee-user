import uuid
from typing import Optional

from fastapi import APIRouter, Depends, Query, Request, status
from core.limiter import limiter
from sqlalchemy.orm import Session

from core.auth_dependencies import get_current_user
from core.database import get_db
from controllers.user_controller import UserController
from schemas.user_schema import UserCreate, UserUpdate, UserResponse, PasswordChange
from services.user_settings_service import get_or_create_user_settings

from core.openapi_responses import api_responses
from schemas import response_schema as contracts

router = APIRouter(prefix="/api/users", tags=["Users"])


@router.post("/", response_model=UserResponse, status_code=status.HTTP_201_CREATED,
    responses=api_responses(400, 401, 403, 404, 409, 422),
)
def create_user(
    data: UserCreate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    return UserController.create_user(db, data, current_user)


@router.get("/", response_model=list[UserResponse],
    responses=api_responses(401, 403),
)
def get_users(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    return UserController.get_users(db, current_user)


@router.get("/me",
    responses=api_responses(401, 403, success=contracts.CurrentUserResponse),
)
def get_current_user_profile(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Return the authenticated user's Logsbee identity and product entitlements."""
    return _identity_context(db, current_user, profile=True)


@router.get("/authorization-context",
    responses=api_responses(401, 403, success=contracts.AuthorizationContextResponse),
)
def get_authorization_context(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Live authorization context without profile initialization writes."""
    return _identity_context(db, current_user, profile=False)


def _identity_context(db, current_user, *, profile):
    from models.user_settings_model import UserSettings
    from services.product_service import ProductService

    role = current_user.user_role
    account = current_user.account
    products = ProductService.list_products(db, current_user)

    user_settings = (get_or_create_user_settings(db, current_user.id) if profile else
                     db.query(UserSettings).filter(UserSettings.user_id == current_user.id).first())
    return {
        "id": str(current_user.id),
        "account_id": str(current_user.account_id) if current_user.account_id else None,
        "first_name": current_user.first_name,
        "last_name": current_user.last_name,
        "email": current_user.email,
        "contact": current_user.contact,
        "is_email_verified": current_user.is_email_verified,
        "is_contact_verified": current_user.is_contact_verified,
        "is_two_factor_authenticated": bool(user_settings and user_settings.two_factor_enabled),
        "role": {
            "id": str(role.id),
            "name": role.name,
            "is_system_role": role.is_system_role,
        } if role else None,
        "permission_codes": sorted(permission.code for permission in role.permissions) if role and role.account_id == current_user.account_id and not role.is_deleted else [],
        "account": {
            "id": str(account.account_id),
            "name": account.name,
            **({"address": account.address} if profile else {}),
            "is_active": account.is_active,
            "is_deleted": account.is_deleted,
        } if account else None,
        "products": [
            {
                "id": str(product.id),
                "code": product.code,
                "name": product.name,
            }
            for product in products
        ],
    }



@router.get("/assignment-members",
    responses=api_responses(401, 403, 422, success=contracts.PaginatedResponse[contracts.AssignmentMemberResponse]),
)
def list_assignment_members(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
    search: str = Query("", max_length=255),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    from fastapi import HTTPException
    from sqlalchemy import select, func, or_
    from models.user_model import User
    from core.user_permissions import check_permission, has_permission

    if not current_user.account_id or not current_user.account or not current_user.account.is_active or current_user.account.is_deleted:
        raise HTTPException(403, "Active organization membership is required.")
    check_permission(current_user, "clients.assign")
    query = select(User).where(User.account_id == current_user.account_id, User.is_deleted.is_(False), User.is_active.is_(True))
    if search.strip():
        term = search.strip()
        query = query.where(or_(User.first_name.contains(term, autoescape=True),
                                User.last_name.contains(term, autoescape=True),
                                User.email.contains(term, autoescape=True)))
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.scalars(query.order_by(User.first_name, User.last_name, User.id).offset((page-1)*page_size).limit(page_size)).all()
    return {"items": [{"id": str(u.id), "first_name": u.first_name, "last_name": u.last_name, "email": u.email, "role_name": u.user_role.name if u.user_role else None,
                        "can_view_clients": has_permission(u, "clients.view"),
                        "can_view_cases": has_permission(u, "cases.view")} for u in rows],
            "pagination": {"page": page, "page_size": page_size, "total_records": total,
                           "total_pages": (total+page_size-1)//page_size, "has_next": page*page_size < total, "has_previous": page > 1}}


@router.get("/membership/{user_id}",
    responses=api_responses(401, 403, 404, 422, success=contracts.MembershipResponse),
)
def verify_same_account_membership(
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Confirm that a target user is active and belongs to the caller's account."""
    from fastapi import HTTPException
    from repositories.user_repository import UserRepository
    from core.user_permissions import has_permission

    if current_user.account_id is None:
        raise HTTPException(status_code=403, detail="Account membership is required.")

    target_user = UserRepository.get_by_id(db, user_id)
    if (
        target_user is None
        or target_user.is_deleted
        or not target_user.is_active
        or target_user.account_id != current_user.account_id
    ):
        raise HTTPException(status_code=404, detail="User not found in your account.")

    return {
        "id": str(target_user.id),
        "account_id": str(target_user.account_id),
        "first_name": target_user.first_name,
        "last_name": target_user.last_name,
        "email": target_user.email,
        "can_view_clients": has_permission(target_user, "clients.view"),
        "can_view_cases": has_permission(target_user, "cases.view"),
    }


@router.get("/{user_id}", response_model=UserResponse,
    responses=api_responses(401, 403, 404, 422),
)
def get_user(
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    return UserController.get_user(db, user_id, current_user)


@router.patch("/{user_id}", response_model=UserResponse,
    responses=api_responses(400, 401, 403, 404, 409, 422),
)
def update_user(
    user_id: uuid.UUID,
    data: UserUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    return UserController.update_user(db, user_id, data, current_user)


@router.delete("/{user_id}",
    responses=api_responses(400, 401, 403, 404, 422, success=contracts.MessageResponse),
)
def delete_user(
    user_id: uuid.UUID,
    reason: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    UserController.delete_user(db, user_id, None, reason, current_user)
    return {"message": "User soft-deleted successfully"}


@router.post("/change-password",
    responses=api_responses(400, 401, 403, 422, 429, success=contracts.MessageResponse),
)
@limiter.limit("5/minute")
def change_password(
    request: Request,
    data: PasswordChange,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user),
):
    return UserController.change_password(db, data, current_user)
