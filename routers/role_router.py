import uuid

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from controllers.role_controller import RoleController
from core.auth_dependencies import get_current_user
from core.database import get_db
from schemas.role_schema import RoleCreate, RoleUpdate, RoleResponse, PermissionResponse

from core.openapi_responses import api_responses
from schemas import response_schema as contracts

router = APIRouter(prefix="/api/roles", tags=["Roles"])


@router.get("/", response_model=list[RoleResponse],
    responses=api_responses(401, 403),
)
def list_roles(db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    return RoleController.list_roles(db, current_user)


@router.get("/permissions", response_model=list[PermissionResponse],
    responses=api_responses(401, 403),
)
def list_permissions(db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    return RoleController.list_permissions(db, current_user)


@router.post("/", response_model=RoleResponse, status_code=status.HTTP_201_CREATED,
    responses=api_responses(400, 401, 403, 409, 422),
)
def create_role(data: RoleCreate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    return RoleController.create_role(db, data, current_user)


@router.patch("/{role_id}", response_model=RoleResponse,
    responses=api_responses(400, 401, 403, 404, 409, 422),
)
def update_role(role_id: uuid.UUID, data: RoleUpdate, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    return RoleController.update_role(db, role_id, data, current_user)


@router.delete("/{role_id}",
    responses=api_responses(400, 401, 403, 404, 409, 422, success=contracts.MessageResponse),
)
def delete_role(role_id: uuid.UUID, db: Session = Depends(get_db), current_user=Depends(get_current_user)):
    return RoleController.delete_role(db, role_id, current_user)
