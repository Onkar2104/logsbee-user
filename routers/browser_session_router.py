"""Same-origin browser flow. Refresh secrets never appear in JSON responses."""
from core.api_errors import CodedHTTPException, ErrorCode
from urllib.parse import urlsplit
from uuid import UUID
from pydantic import BaseModel
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session
from core.config import settings
from core.database import get_db
from core.limiter import limiter
from models.security_model import UserSession, SessionRefreshToken
from schemas.auth_schema import LoginRequest, VerifyLoginOTPRequest
from services.auth_service import LoginService
from services.account_security_service import create_session, rotate_refresh, token_digest, lock_user, now_utc, event

from core.openapi_responses import api_responses, BROWSER_LOGIN_EXAMPLES, BROWSER_TOKEN_EXAMPLE
from schemas import response_schema as contracts

router = APIRouter(prefix="/api/auth/session", tags=["Browser sessions"])
COOKIE = "docsbee_refresh"

class LogoutRequest(BaseModel):
    expected_session_id: UUID | None = None

def check_origin(request):
    if not settings.security_browser_sessions_enabled:
        raise HTTPException(503, "Managed browser sessions are not enabled")
    origin = request.headers.get("origin")
    allowed = {value.strip() for value in settings.security_allowed_origins.split(",") if value.strip()}
    if not origin or origin not in allowed or origin == "null" or "*" in allowed:
        raise HTTPException(403, "Untrusted request origin")
    parsed = urlsplit(origin)
    if settings.security_cookie_secure and parsed.scheme != "https":
        raise HTTPException(403, "HTTPS is required")
    if not settings.security_cookie_secure and (parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}):
        raise HTTPException(403, "Insecure cookies are restricted to local development")

def cookie_response(response, tokens):
    access, refresh, expiry = tokens
    remaining = max(0, int((expiry - now_utc()).total_seconds()))
    response.set_cookie(COOKIE, refresh, max_age=remaining, path=settings.security_cookie_path, httponly=True, secure=settings.security_cookie_secure, samesite="lax")
    response.headers["Cache-Control"] = "no-store"
    return {"access_token": access, "token_type": "bearer", "requires_2fa": False}

@router.post("/password",
    responses=api_responses(400, 401, 403, 422, 429, 502, 503, success=contracts.BrowserTokenResponse | contracts.BrowserOtpChallengeResponse, examples=BROWSER_LOGIN_EXAMPLES, cookie=True, description="Access token or email challenge; refresh is handled by the cookie"),
)
@limiter.limit("5/minute")
def browser_login(request: Request, response: Response, data: LoginRequest, db: Session = Depends(get_db)):
    check_origin(request)
    response.headers["Cache-Control"] = "no-store"
    return LoginService.login(db, str(data.email).lower(), data.password.get_secret_value(),
        issue_tokens=lambda user, version: cookie_response(response, create_session(db, user.id, version, request.headers.get("user-agent"))))

@router.post("/verify-otp",
    responses=api_responses(400, 401, 403, 422, 429, 503, success=contracts.BrowserTokenResponse, examples=BROWSER_TOKEN_EXAMPLE, cookie=True),
)
@limiter.limit("5/minute")
def browser_verify(request: Request, response: Response, data: VerifyLoginOTPRequest, db: Session = Depends(get_db)):
    check_origin(request)
    if not data.otp.isascii() or not data.otp.isdigit() or len(data.otp) != 6:
        raise CodedHTTPException(400, "Invalid verification code", code=ErrorCode.INVALID_OTP)
    return LoginService.verify_login_otp(db, data.challenge_id, data.otp,
        issue_tokens=lambda user, version: cookie_response(response, create_session(db, user.id, version, request.headers.get("user-agent"))))

@router.post("/refresh",
    responses=api_responses(401, 403, 429, 503, success=contracts.BrowserTokenResponse, examples=BROWSER_TOKEN_EXAMPLE, cookie=True),
)
@limiter.limit("30/minute")
def browser_refresh(request: Request, response: Response, db: Session = Depends(get_db)):
    check_origin(request)
    return cookie_response(response, rotate_refresh(db, request.cookies.get(COOKIE)))

@router.post("/logout",
    responses=api_responses(403, 409, 422, 429, 503, success=contracts.MessageResponse, cookie=True),
)
@limiter.limit("15/minute")
def browser_logout(request: Request, response: Response, data: LogoutRequest, db: Session = Depends(get_db)):
    check_origin(request)
    secret = request.cookies.get(COOKIE)
    if secret and len(secret) <= 200:
        token = db.scalar(select(SessionRefreshToken).where(SessionRefreshToken.token_hash == token_digest(secret)))
        row = db.get(UserSession, token.session_id) if token else None
        if row and data.expected_session_id and row.id != data.expected_session_id:
            raise HTTPException(409, 'This browser session has changed in another tab')
        if row:
            user = lock_user(db, row.user_id)
            row = db.scalar(select(UserSession).where(UserSession.id == row.id).execution_options(populate_existing=True).with_for_update())
            if user and row and row.revoked_at is None:
                row.revoked_at = now_utc()
                row.revoked_reason = "logout"
                event(db, user.id, "logout", device=row.device_label)
                db.commit()
    response.delete_cookie(COOKIE, path=settings.security_cookie_path, secure=settings.security_cookie_secure, httponly=True, samesite="lax")
    response.headers["Cache-Control"] = "no-store"
    return {"message": "Signed out"}
