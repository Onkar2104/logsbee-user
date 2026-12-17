"""Public response contracts for Swagger. These models document existing wire shapes.

They are used as additional OpenAPI response models, not as new serializers,
so existing clients receive exactly the same JSON as before.
"""
from datetime import datetime
from typing import Any, Generic, Literal, TypeVar
from uuid import UUID

from pydantic import BaseModel, Field
from schemas.user_schema import UserResponse


class MessageResponse(BaseModel):
    message: str = Field(description="Human-readable information. Do not use the text as a machine-readable code.")


class SignInRequiredResponse(MessageResponse):
    sign_in_required: bool = Field(description="Whether the client must clear its session and request sign-in again.")


class HealthResponse(BaseModel):
    status: Literal["healthy"]


class OrganizationAvailabilityResponse(BaseModel):
    available: bool


class OrganizationNameResponse(BaseModel):
    account_id: UUID
    name: str


class RegistrationStatusResponse(BaseModel):
    status: str = Field(description="Registration state, normally pending, verified, or expired.")
    organization_name: str
    administrator_email: str | None
    expires_at: datetime | None


class IdentityRole(BaseModel):
    id: UUID
    name: str
    is_system_role: bool


class IdentityAccount(BaseModel):
    id: UUID
    name: str
    is_active: bool
    is_deleted: bool


class ProfileAccount(IdentityAccount):
    address: str | None


class IdentityProduct(BaseModel):
    id: UUID
    code: str
    name: str


class AuthorizationContextResponse(BaseModel):
    id: UUID
    account_id: UUID | None
    first_name: str
    last_name: str
    email: str
    contact: str | None
    is_email_verified: bool
    is_contact_verified: bool
    is_two_factor_authenticated: bool
    role: IdentityRole | None
    permission_codes: list[str] = Field(description="Effective custom-role permission codes.")
    account: IdentityAccount | None
    products: list[IdentityProduct]


class CurrentUserResponse(AuthorizationContextResponse):
    account: ProfileAccount | None


class SecurityPagination(BaseModel):
    page: int = Field(ge=1)
    page_size: int = Field(ge=1)
    total_records: int = Field(ge=0)
    has_next: bool
    has_previous: bool


class Pagination(SecurityPagination):
    total_pages: int = Field(ge=0)


T = TypeVar("T")


class PaginatedResponse(BaseModel, Generic[T]):
    items: list[T]
    pagination: Pagination


class AssignmentMemberResponse(BaseModel):
    id: UUID
    first_name: str
    last_name: str
    email: str
    role_name: str | None
    can_view_clients: bool
    can_view_cases: bool


class MembershipResponse(BaseModel):
    id: UUID
    account_id: UUID
    first_name: str
    last_name: str
    email: str
    can_view_clients: bool
    can_view_cases: bool


class EmployeeResponse(UserResponse):
    is_active: bool
    role_name: str | None


class EmployeeActivityResponse(BaseModel):
    id: UUID
    actor_id: UUID
    employee_id: UUID | None
    action: str
    details: dict[str, Any] = Field(description="Action-specific audit metadata.")
    created_at: datetime


class EmployeeStatusResponse(BaseModel):
    id: UUID
    is_active: bool


class EmployeeDeletionResponse(EmployeeStatusResponse):
    is_deleted: bool


class InvitationResponse(BaseModel):
    id: UUID
    email: str
    first_name: str
    last_name: str
    role_id: UUID
    status: Literal["pending", "expired", "accepted"]
    sent_at: datetime
    expires_at: datetime
    resend_after: int = Field(ge=0, description="Seconds until another code may be requested.")


class InvitationCancelledResponse(BaseModel):
    cancelled: Literal[True]


class ProductAssignmentResponse(MessageResponse):
    enabled_product_count: int = Field(ge=0)


class AccessTokenResponse(BaseModel):
    access_token: str = Field(description="Short-lived bearer token.", examples=["<access-token>"])
    token_type: Literal["bearer"]


class BrowserTokenResponse(AccessTokenResponse):
    requires_2fa: Literal[False]


class BrowserOtpChallengeResponse(BaseModel):
    requires_2fa: Literal[True]
    challenge_id: UUID
    message: str
    resend_cooldown_seconds: int = Field(ge=0)
    expires_in_seconds: int = Field(gt=0)


class SessionResponse(BaseModel):
    id: UUID
    device_label: str
    current: bool
    created_at: datetime
    last_active_at: datetime
    expires_at: datetime


class SessionsResponse(BaseModel):
    managed_session: bool
    items: list[SessionResponse]
    pagination: SecurityPagination


class SecurityActivityResponse(BaseModel):
    id: UUID
    event_type: str
    outcome: str
    device_label: str | None
    created_at: datetime


class SecurityActivityPageResponse(BaseModel):
    items: list[SecurityActivityResponse]
    pagination: SecurityPagination


class SecurityPreferenceResponse(BaseModel):
    new_login_alerts: bool


class ErrorResponse(BaseModel):
    detail: str = Field(description="Existing API error message; handle the HTTP status rather than matching this text.")


class ValidationIssue(BaseModel):
    type: str
    loc: list[str | int]
    msg: str


class ValidationErrorResponse(BaseModel):
    detail: list[ValidationIssue] = Field(description="Field errors; submitted values and validation context are not returned.")


class RateLimitResponse(BaseModel):
    error: str = Field(description="SlowAPI request rate-limit message.")
