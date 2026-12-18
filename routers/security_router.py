"""Personal security settings; authenticated user identity is authoritative."""
from core.api_errors import CodedHTTPException, ErrorCode
from typing import Literal
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import select, update, func
from sqlalchemy.orm import Session
from core.auth_dependencies import get_current_user, security
from core.database import get_db
from core.limiter import limiter
from core.security import decode_token, verify_password
from models.security_model import UserSession, SecurityEvent, SecurityPreference
from services.account_security_service import event, lock_user, now_utc, revoke_all, eligible
from services.security_challenge_service import consume_code
from services.user_settings_service import get_or_create_user_settings
from services.verification_service import VerificationService
from schemas.verification_schema import OtpSubmissionResponse

from core.openapi_responses import api_responses
from schemas import response_schema as contracts

router = APIRouter(prefix="/api/users/me", tags=["Account security"])

class Reauthenticate(BaseModel):
    current_password: SecretStr
    purpose: Literal["password_change", "two_factor_change"]

class TwoFactorChange(BaseModel):
    current_password: SecretStr
    enabled: bool
    otp: str = Field(pattern=r"^[0-9]{6}$")

class AlertPreference(BaseModel):
    new_login_alerts: bool

def confirmed_user(db, current_user, password):
    expected = current_user.session_version
    user = lock_user(db, current_user.id)
    if not eligible(user) or user.session_version != expected:
        raise CodedHTTPException(401, "Sign in again", code=ErrorCode.SESSION_EXPIRED)
    if not verify_password(password.get_secret_value(), user.password_hash):
        raise CodedHTTPException(400, "Current password is incorrect", code=ErrorCode.INCORRECT_CURRENT_PASSWORD)
    return user

def session_id(credentials):
    sid = decode_token(credentials.credentials, "access").get("sid")
    return UUID(sid) if sid else None

def paginate(db, query, model, page, order):
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.scalars(query.order_by(order.desc(), model.id.desc()).offset((page-1)*10).limit(10)).all()
    return rows, {"page":page,"page_size":10,"total_records":total,"has_next":page*10<total,"has_previous":page>1}

@router.post(
    "/security/reauthenticate",
    response_model=OtpSubmissionResponse,
    summary="Request a password-confirmed security challenge",
    responses=api_responses(400, 401, 403, 404, 422, 429, 502),
)
@limiter.limit("5/minute")
def reauthenticate(request: Request, data: Reauthenticate, db: Session=Depends(get_db), current_user=Depends(get_current_user)):
    user = confirmed_user(db, current_user, data.current_password)
    return VerificationService.send_otp(db, user.id, "email", purpose=data.purpose)

@router.post("/security/two-factor",
    responses=api_responses(400, 401, 403, 422, 429, success=contracts.SignInRequiredResponse),
)
@limiter.limit("5/minute")
def two_factor(request: Request, data: TwoFactorChange, db: Session=Depends(get_db), current_user=Depends(get_current_user)):
    user = confirmed_user(db, current_user, data.current_password)
    settings_row = get_or_create_user_settings(db, user.id, commit=False)
    if settings_row.two_factor_enabled == data.enabled:
        return {"message":"No change required","sign_in_required":False}
    consume_code(db, user, "two_factor_change", data.otp)
    settings_row.two_factor_enabled = data.enabled
    revoke_all(db, user, "two_factor_enabled" if data.enabled else "two_factor_disabled")
    db.commit()
    return {"message":"Two-factor authentication updated. Sign in again.","sign_in_required":True}

@router.get("/sessions",
    responses=api_responses(401, 403, 422, success=contracts.SessionsResponse),
)
def sessions(page: int=Query(1,ge=1), db: Session=Depends(get_db), current_user=Depends(get_current_user), credentials: HTTPAuthorizationCredentials=Depends(security)):
    sid = session_id(credentials)
    query = select(UserSession).where(UserSession.user_id==current_user.id, UserSession.revoked_at.is_(None), UserSession.expires_at>now_utc(), UserSession.session_version==current_user.session_version)
    rows, pagination = paginate(db, query, UserSession, page, UserSession.last_active_at)
    return {"managed_session":sid is not None,"items":[{"id":str(row.id),"device_label":row.device_label,"current":row.id==sid,"created_at":row.created_at.isoformat()+"Z","last_active_at":row.last_active_at.isoformat()+"Z","expires_at":row.expires_at.isoformat()+"Z"} for row in rows],"pagination":pagination}

@router.delete("/sessions/{target_id}",
    responses=api_responses(401, 403, 404, 422, success=contracts.SignInRequiredResponse),
)
def revoke_session(target_id: UUID, db: Session=Depends(get_db), current_user=Depends(get_current_user), credentials: HTTPAuthorizationCredentials=Depends(security)):
    user=lock_user(db,current_user.id)
    row=db.scalar(select(UserSession).where(UserSession.id==target_id,UserSession.user_id==user.id).with_for_update())
    if not row:
        raise HTTPException(404,"Session not found")
    if row.revoked_at is None:
        row.revoked_at=now_utc()
        row.revoked_reason="remote_logout"
        event(db,user.id,"session_revoked",device=row.device_label)
        db.commit()
    return {"message":"Session revoked","sign_in_required":target_id==session_id(credentials)}

@router.post("/sessions/revoke-others",
    responses=api_responses(401, 403, 409, success=contracts.MessageResponse),
)
def revoke_others(db: Session=Depends(get_db), current_user=Depends(get_current_user), credentials: HTTPAuthorizationCredentials=Depends(security)):
    sid=session_id(credentials)
    if sid is None:
        raise HTTPException(409,"Sign in with managed browser sessions first")
    user=lock_user(db,current_user.id)
    # Individual revocation applies to managed sessions only.
    db.execute(update(UserSession).where(UserSession.user_id==user.id,UserSession.id!=sid,UserSession.revoked_at.is_(None)).values(revoked_at=now_utc(),revoked_reason="remote_logout"))
    event(db,user.id,"other_sessions_revoked",notify=True)
    db.commit()
    return {"message":"Other managed sessions revoked"}

@router.post("/sessions/revoke-all",
    responses=api_responses(401, 403, success=contracts.SignInRequiredResponse),
)
def revoke_everywhere(db: Session=Depends(get_db), current_user=Depends(get_current_user)):
    user=lock_user(db,current_user.id)
    revoke_all(db,user,"all_sessions_revoked")
    db.commit()
    return {"message":"All sessions revoked","sign_in_required":True}

@router.get("/security/activity",
    responses=api_responses(401, 403, 422, success=contracts.SecurityActivityPageResponse),
)
def activity(page:int=Query(1,ge=1), filter:Literal["all","success","failed","security"]="all", db:Session=Depends(get_db), current_user=Depends(get_current_user)):
    from datetime import timedelta
    from core.config import settings
    query=select(SecurityEvent).where(SecurityEvent.user_id==current_user.id,SecurityEvent.created_at>=now_utc()-timedelta(days=settings.security_activity_retention_days))
    if filter=="success":query=query.where(SecurityEvent.event_type=="login_success")
    elif filter=="failed":query=query.where(SecurityEvent.event_type=="login_failed")
    elif filter=="security":query=query.where(SecurityEvent.event_type.not_in(["login_success","login_failed"]))
    rows,pagination=paginate(db,query,SecurityEvent,page,SecurityEvent.created_at)
    return {"items":[{"id":str(row.id),"event_type":row.event_type,"outcome":row.outcome,"device_label":row.device_label,"created_at":row.created_at.isoformat()+"Z"} for row in rows],"pagination":pagination}

@router.get("/security/preferences",
    responses=api_responses(401, 403, success=contracts.SecurityPreferenceResponse),
)
def preferences(db: Session=Depends(get_db), current_user=Depends(get_current_user)):
    row=db.get(SecurityPreference,current_user.id)
    return {"new_login_alerts":bool(row and row.new_login_alerts)}

@router.patch("/security/preferences",
    responses=api_responses(401, 403, 422, success=contracts.SecurityPreferenceResponse),
)
def update_preferences(data:AlertPreference, db:Session=Depends(get_db),current_user=Depends(get_current_user)):
    user=lock_user(db,current_user.id)
    row=db.get(SecurityPreference,user.id)
    if not row:
        row=SecurityPreference(user_id=user.id)
        db.add(row)
    row.new_login_alerts=data.new_login_alerts
    db.commit()
    return {"new_login_alerts":data.new_login_alerts}
