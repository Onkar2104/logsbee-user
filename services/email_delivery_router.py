"""Route existing identity email workflows to the configured transport."""

from datetime import datetime, timezone
from math import ceil
from typing import Literal
from uuid import UUID

from pydantic import ValidationError

from core.config import settings
from core.external_email_client import (
    EmailRequest,
    EmailSubmissionRejected,
    NoticeVariables,
    OtpVariables,
    get_external_email_client,
)
from providers.email_provider import (
    EmailProvider,
    delivery_failure_reason,
    email_configuration_issues,
)

OtpTemplate = Literal[
    "registration_otp",
    "email_verification_otp",
    "login_otp",
    "two_factor_otp",
    "password_reset_otp",
    "password_change_otp",
    "employee_invitation_otp",
]


def as_utc(instant: datetime) -> datetime:
    return (
        instant.replace(tzinfo=timezone.utc)
        if instant.tzinfo is None
        else instant.astimezone(timezone.utc)
    )


def recovery_email_configuration_issues() -> list[str]:
    return [] if settings.email_delivery_mode == "external" else email_configuration_issues()


def send_identity_otp(
    recipient: str,
    otp: str,
    template: OtpTemplate,
    event_key: str,
    issued_at: datetime,
    expires_at: datetime,
) -> None:
    if settings.email_delivery_mode == "internal":
        EmailProvider.send_otp(recipient, otp)
        return

    # Use the persisted issuance window so a repeated submission has the same payload.
    duration = ceil((as_utc(expires_at) - as_utc(issued_at)).total_seconds() / 60)
    try:
        request = EmailRequest(
            idempotency_key=f"{template}:{event_key}",
            recipient=recipient,
            template_name=template,
            variables=OtpVariables(code=otp, expires_in_minutes=duration),
            priority="critical",
            expires_at=as_utc(expires_at),
        )
    except ValidationError:
        raise EmailSubmissionRejected("Invalid verification email request") from None
    get_external_email_client().submit(request)


def send_registration_expiration_email(
    recipient: str,
    admin_name: str,
    organization: str,
    expires_at: datetime,
    verification_url: str,
    account_id: UUID,
) -> bool:
    expiry_display = as_utc(expires_at).strftime("%d %b %Y, %H:%M UTC")
    if settings.email_delivery_mode == "internal":
        EmailProvider.send_registration_expiration_reminder(
            recipient,
            admin_name,
            organization,
            expiry_display,
            verification_url,
        )
        return False
    greeting = f"Hello {admin_name}," if admin_name else "Hello,"
    details = f"{greeting}\n\nThe registration for {organization} expires on {expiry_display}."
    try:
        request = EmailRequest(
            idempotency_key=f"registration-expiration:{account_id}:{as_utc(expires_at):%Y%m%dT%H%M%S%f}",
            recipient=recipient,
            template_name="registration_expiration_reminder",
            variables=NoticeVariables(details=details, action_url=verification_url),
            expires_at=as_utc(expires_at),
        )
    except ValidationError:
        raise EmailSubmissionRejected("Invalid registration reminder request") from None
    get_external_email_client().submit(request)
    return True


def send_security_email(recipient: str, label: str, event_time: datetime, outbox_id: UUID) -> bool:
    display_time = as_utc(event_time).strftime("%Y-%m-%d %H:%M UTC")
    if settings.email_delivery_mode == "internal":
        EmailProvider.send_security_alert(recipient, label, display_time)
        return False
    try:
        request = EmailRequest(
            idempotency_key=f"security-event:{outbox_id}",
            recipient=recipient,
            template_name="security_alert",
            variables=NoticeVariables(details=f"{label}\nEvent time: {display_time}"),
            priority="high",
        )
    except ValidationError:
        raise EmailSubmissionRejected("Invalid security email request") from None
    get_external_email_client().submit(request)
    return True


def email_failure_category(error: Exception) -> str:
    if settings.email_delivery_mode == "external":
        return type(error).__name__
    return delivery_failure_reason(error)
