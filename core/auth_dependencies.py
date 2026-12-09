from core.performance import measure
from uuid import UUID

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from core.database import get_db
from core.config import settings
from core.security import decode_token
from repositories.user_repository import UserRepository
from services.account_security_service import validate_session


security = HTTPBearer()
optional_security = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: Session = Depends(get_db),
):
    return _resolve_current_user(credentials, db)


def get_optional_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(optional_security),
    db: Session = Depends(get_db),
):
    """Resolve a valid session when supplied; public requests may omit auth."""
    if credentials is None:
        return None
    return _resolve_current_user(credentials, db)


@measure("auth")
def _resolve_current_user(credentials, db):
    payload = decode_token(credentials.credentials, expected_type="access")

    try:
        user_id = UUID(payload["sub"])
    except (ValueError, TypeError, KeyError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token subject",
        )

    user = UserRepository.get_by_id(db, user_id)

    if not user or user.is_deleted or not user.is_active or payload.get('sv', 0) != user.session_version:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or inactive",
        )

    # Account users cannot continue using tokens after their organization
    # has been suspended or soft-deleted. Platform Super Admin has no account.
    if user.account_id is not None:
        account = user.account
        if account is None or not account.is_active or account.is_deleted:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This account is inactive.",
            )

    if payload.get('sid') is not None:
        validate_session(db, user, payload['sid'])
    elif not settings.security_legacy_tokens_enabled:
        raise HTTPException(401, 'Sign in again to establish a managed session')
    return user
