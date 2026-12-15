"""Pooled, authenticated submission to the centralized email queue."""

import logging
from datetime import datetime, timezone
from threading import Lock
from time import perf_counter, time
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

import httpx2 as httpx
import jwt
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from core.config import settings

log = logging.getLogger(__name__)

EMAIL_SERVICE_PRODUCT = "logsbee"
EMAIL_TOKEN_LIFETIME_SECONDS = 300
EMAIL_TOKEN_RENEWAL_SECONDS = 30
EMAIL_HTTP_LIMITS = httpx.Limits(max_connections=32, max_keepalive_connections=16)


class EmailSubmissionRejected(RuntimeError):
    """The service or local validation rejected the request before acceptance."""


class EmailSubmissionUnknown(RuntimeError):
    """The request may have reached the queue without a verifiable response."""


class OtpVariables(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    code: str = Field(pattern=r"^[0-9]{6}$", repr=False)
    expires_in_minutes: int = Field(ge=1, le=120)


class NoticeVariables(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    details: str = Field(min_length=1, max_length=2000, repr=False)
    action_url: str | None = Field(default=None, max_length=2048, repr=False)

    @field_validator("action_url")
    @classmethod
    def validate_action_url(cls, value: str | None) -> str | None:
        if value is None:
            return value
        url = urlsplit(value)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username is not None
            or url.password is not None
            or any(char.isspace() or ord(char) < 32 for char in value)
        ):
            raise ValueError("The registration link must be an absolute HTTPS URL")
        return value


class EmailRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    idempotency_key: str = Field(pattern=r"^[A-Za-z0-9._:-]{1,128}$")
    recipient: EmailStr = Field(repr=False)
    template_name: Literal[
        "registration_otp",
        "email_verification_otp",
        "login_otp",
        "two_factor_otp",
        "password_reset_otp",
        "password_change_otp",
        "employee_invitation_otp",
        "security_alert",
        "registration_expiration_reminder",
    ]
    variables: OtpVariables | NoticeVariables = Field(repr=False)
    priority: Literal["normal", "high", "critical"] = "normal"
    expires_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def validate_template_payload(self) -> "EmailRequest":
        if self.template_name.endswith("_otp"):
            if (
                not isinstance(self.variables, OtpVariables)
                or self.expires_at is None
                or self.priority != "critical"
            ):
                raise ValueError("OTP email requests require a code and a critical delivery window")
        elif not isinstance(self.variables, NoticeVariables):
            raise ValueError("Notification email requests require details")
        elif self.template_name == "registration_expiration_reminder" and (
            not self.variables.action_url or self.expires_at is None
        ):
            raise ValueError("Registration reminders require a resume URL and expiration")
        return self


class EmailQueueStatus(BaseModel):
    email_id: UUID
    status: Literal[
        "queued",
        "scheduled",
        "processing",
        "retrying",
        "accepted",
        "delivered",
        "failed",
        "bounced",
        "cancelled",
        "expired",
        "delivery_unknown",
    ]
    priority: Literal["normal", "high", "critical"]
    attempt_count: int = Field(ge=0)
    created_at: AwareDatetime
    scheduled_at: AwareDatetime | None


class EmailQueueResponse(BaseModel):
    success: Literal[True]
    code: Literal["EMAIL_QUEUED"]
    message: str = Field(repr=False)
    data: EmailQueueStatus


class ExternalEmailClient:
    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self._signing_key = settings.email_service_signing_key
        self._client_name = settings.email_service_client_name
        self._key_id = settings.email_service_key_id
        self._token_lock = Lock()
        self._token = ""
        self._token_expiry = 0
        self._http_client = httpx.Client(
            base_url=settings.email_service_base_url.rstrip("/") + "/",
            timeout=settings.email_service_timeout_seconds,
            limits=EMAIL_HTTP_LIMITS,
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )

    def close(self) -> None:
        self._http_client.close()

    def _service_token(self) -> str:
        with self._token_lock:
            now = int(time())
            if now >= self._token_expiry - EMAIL_TOKEN_RENEWAL_SECONDS:
                self._token_expiry = now + EMAIL_TOKEN_LIFETIME_SECONDS
                self._token = jwt.encode(
                    {
                        "iss": self._client_name,
                        "sub": self._client_name,
                        "aud": "logsbee-email-service",
                        "iat": now,
                        "nbf": now,
                        "exp": self._token_expiry,
                        "product": EMAIL_SERVICE_PRODUCT,
                        "permissions": ["email:send"],
                    },
                    self._signing_key,
                    algorithm="RS256",
                    headers={"kid": self._key_id},
                )
            return self._token

    def submit(self, request: EmailRequest) -> EmailQueueStatus:
        started = perf_counter()
        outcome = "unknown"
        email_id = None
        try:
            if request.expires_at is not None and request.expires_at <= datetime.now(timezone.utc):
                raise EmailSubmissionRejected("Delivery window expired")
            response = self._http_client.post(
                "emails/send",
                json=request.model_dump(mode="json", exclude_none=True),
                headers={"Authorization": f"Bearer {self._service_token()}"},
            )
            if response.status_code == 202:
                status = EmailQueueResponse.model_validate_json(response.content).data
                if status.priority != request.priority:
                    raise EmailSubmissionUnknown("Queue response priority did not match")
                outcome = "queue_accepted"
                email_id = status.email_id
                return status
            if 400 <= response.status_code < 500:
                raise EmailSubmissionRejected(
                    f"Email submission rejected (HTTP {response.status_code})"
                )
            raise EmailSubmissionUnknown(
                f"Email submission outcome unknown (HTTP {response.status_code})"
            )
        except EmailSubmissionRejected:
            outcome = "rejected"
            raise
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            outcome = "connection_unavailable"
            raise EmailSubmissionRejected("Email service connection unavailable") from None
        except (httpx.HTTPError, ValidationError):
            raise EmailSubmissionUnknown("Email submission outcome could not be verified") from None
        finally:
            log.info(
                "External email template=%s outcome=%s email_id=%s duration_ms=%.2f",
                request.template_name,
                outcome,
                email_id,
                (perf_counter() - started) * 1000,
            )


_client_lock = Lock()
_client: ExternalEmailClient | None = None


def get_external_email_client() -> ExternalEmailClient:
    global _client
    with _client_lock:
        if _client is None:
            _client = ExternalEmailClient()
        return _client


def start_email_delivery() -> None:
    log.info("Email delivery mode=%s", settings.email_delivery_mode)
    if settings.email_delivery_mode == "external":
        get_external_email_client()


def close_external_email_client() -> None:
    global _client
    with _client_lock:
        if _client is not None:
            _client.close()
            _client = None
