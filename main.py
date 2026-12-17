from contextlib import asynccontextmanager

from core.performance import PerformanceMiddleware
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from core.config import settings
from core.openapi_responses import api_responses
from schemas.response_schema import HealthResponse
from core.external_email_client import close_external_email_client, start_email_delivery

from core.database import engine
from models.base import Base
# Import every model before create_all so SQLAlchemy registers its table.
from models.account_model import Account
from models.user_model import User
from models.user_role_model import UserRole
from models.permission_model import Permission
from models.role_permission_model import RolePermission
from models.product_model import Product
from models.account_product_model import AccountProduct
from models.user_product_model import UserProduct
from models.otp_verification_model import VerificationOTP
from models.password_reset_otp_model import PasswordResetOTP
from models.password_history_model import PasswordHistory
from models.user_settings_model import UserSettings
import models.security_model

from routers.internal_reminder_router import router as internal_reminder_router
from routers.user_router import router as user_router
from routers.employee_router import router as employee_router
from routers.employee_invitation_router import router as employee_invitation_router
from routers.account_router import router as account_router
from routers.role_router import router as role_router
from routers.product_router import router as product_router
from routers.verification_router import router as verification_router
from routers.forgot_password_router import router as forgot_password_router
from routers.auth_router import router as auth_router
from routers.browser_session_router import router as browser_session_router
from routers.security_router import router as security_router
from core.role_seed import seed_roles
from core.permission_catalogue import seed_permissions
from core.limiter import limiter

from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded


@asynccontextmanager
async def email_delivery_lifespan(_application: FastAPI):
    start_email_delivery()
    try:
        yield
    finally:
        close_external_email_client()


app = FastAPI(
    title="LogsBee User API",
    description="Identity, organization, employee, authentication and account security API. Response schemas document the existing JSON contracts; browser refresh credentials remain in HttpOnly cookies. See individual operations for status-specific responses.",
    lifespan=email_delivery_lifespan,
)
app.add_middleware(PerformanceMiddleware)

# CORS origins are configured through CORS_ORIGINS in the environment.
cors_origins = [
    origin.strip()
    for origin in settings.cors_origins.split(",")
    if origin.strip()
]
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


@app.exception_handler(RequestValidationError)
async def safe_validation_error(request: Request, exc: RequestValidationError):
    # Retain standard 422 error locations/messages, never echo submitted secrets
    # (including validation failures involving a complete request body).
    detail = [{"type": err.get("type", "validation_error"),
               "loc": list(err.get("loc", ())),
               "msg": err.get("msg", "Invalid input")}
              for err in exc.errors()]
    return JSONResponse(status_code=422, content={"detail": detail})

# For a new database this creates the schema. Existing databases require
# explicit migrations; create_all does not alter existing table definitions.
Base.metadata.create_all(bind=engine)
seed_roles()
seed_permissions()

app.include_router(account_router)
app.include_router(role_router)
app.include_router(product_router)
app.include_router(security_router)
app.include_router(user_router)
app.include_router(internal_reminder_router)
# Register the static invitation paths before /employees/{employee_id}.
# Starlette matches routes in registration order, before UUID validation.
app.include_router(employee_invitation_router)
app.include_router(employee_router)
app.include_router(verification_router)
app.include_router(forgot_password_router)
app.include_router(auth_router)
app.include_router(browser_session_router)


@app.get("/health", response_model=HealthResponse, tags=["Health"], responses=api_responses())
def health_check():
    return {"status": "healthy"}


# Wrap the complete ASGI application so CORS headers are also present on
# unhandled 500 responses (useful while diagnosing backend exceptions).
app = CORSMiddleware(
    app=app,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Server-Timing"],
)
