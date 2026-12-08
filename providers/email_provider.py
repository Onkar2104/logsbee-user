import logging
import smtplib
import requests
from email.message import EmailMessage
from email.headerregistry import Address
from pathlib import Path
from html import escape
import base64

from core.config import settings

logger = logging.getLogger(__name__)


LOGO_PATH = Path(__file__).resolve().parent / 'assets' / 'docsbee-logo.png'
LOGO_CID = 'docsbee-logo'


def otp_expiry_label():
    seconds = settings.otp_expiry_seconds
    if seconds % 60 == 0:
        minutes = seconds // 60
        return f"{minutes} minute" + ("" if minutes == 1 else "s")
    return f"{seconds} seconds"


def email_configuration_issues():
    provider = settings.email_provider.strip().lower()
    required = {
        "smtp": (("GMAIL_ADDRESS", settings.gmail_address), ("GMAIL_APP_PASSWORD", settings.gmail_app_password), ("SMTP_HOST", settings.smtp_host)),
        "mailjet": (("MAILJET_APIKEY_PUBLIC", settings.mailjet_apikey_public), ("MAILJET_APIKEY_PRIVATE", settings.mailjet_apikey_private), ("MAILJET_SENDER_EMAIL", settings.mailjet_sender_email)),
    }
    if provider not in required:
        return ["EMAIL_PROVIDER (smtp or mailjet)"]
    return [name for name, value in required[provider] if not value or not value.strip()]


def delivery_failure_reason(exc):
    # Only emit controlled labels/codes, never provider response bodies,
    # exception messages, addresses, credentials, or verification codes.
    if isinstance(exc, smtplib.SMTPResponseException):
        return f"SMTP_{exc.smtp_code}"
    if isinstance(exc, requests.HTTPError):
        return f"HTTP_{exc.response.status_code}" if exc.response is not None else "HTTP_ERROR"
    if isinstance(exc, (TimeoutError, requests.Timeout)):
        return "TIMEOUT"
    if isinstance(exc, FileNotFoundError):
        return "EMAIL_ASSET_MISSING"
    cause = exc.__cause__
    if cause is not None and cause is not exc:
        return delivery_failure_reason(cause)
    return type(exc).__name__


def _logo_bytes():
    try:
        return LOGO_PATH.read_bytes()
    except OSError:
        logger.warning("Email branding image unavailable; delivering text branding instead")
        return None


def _otp_html(otp):
    brand = escape(settings.email_brand_name)
    return f'''<!doctype html><html lang="en"><body style="margin:0;padding:24px 12px;background:#f5f7fb;font-family:Arial,sans-serif;color:#19263d">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0"><tr><td align="center"><table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:520px;background:#fff;border:1px solid #e1e7ef;border-radius:12px">
<tr><td style="padding:22px;border-bottom:1px solid #e1e7ef"><img src="cid:{LOGO_CID}" alt="DocsBee logo" width="44" height="44" style="vertical-align:middle;margin-right:10px"><strong style="font-size:21px;vertical-align:middle;color:#19263d">{brand}</strong></td></tr>
<tr><td style="padding:24px;line-height:1.65"><h1 style="font-size:21px;margin:0 0 16px">Your {brand} verification code</h1><p>Hello,</p><p>Your verification code is:</p><div style="background:#edf2ff;color:#2447b7;padding:18px;text-align:center;font-size:28px;font-weight:bold;letter-spacing:5px;border-radius:8px">{escape(str(otp))}</div><p>This code expires in {otp_expiry_label()}. Do not share this code with anyone.</p><p>If you did not request this code, you can ignore this email.</p><p>Regards,<br>{brand} Team</p></td></tr></table></td></tr></table></body></html>'''


class EmailProvider:

    @staticmethod
    def send_registration_expiration_reminder(to_email: str, admin_name: str, organization_name: str, expires_at: str, verification_url: str) -> None:
        brand = escape(settings.email_brand_name)
        safe_admin = escape(admin_name or "there")
        safe_organization = escape(organization_name)
        safe_expiration = escape(expires_at)
        safe_url = escape(verification_url, quote=True)
        subject = "Your DocsBee registration expires soon"
        body = (
            f"Hello {admin_name or 'there'},\n\nYour registration for {organization_name} is awaiting email verification.\n\n"
            f"Please verify your email address before {expires_at} to complete your DocsBee registration.\n\n"
            "If your email address is not verified before the deadline, your organization name reservation will expire and you will need to register again.\n\n"
            f"Continue registration or request a new code: {verification_url}\n\nThank you,\nThe {settings.email_brand_name} Team"
        )
        html = f'''<!doctype html><html lang="en"><body style="margin:0;padding:24px 12px;background:#f5f7fb;font-family:Arial,sans-serif;color:#19263d">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0"><tr><td align="center"><table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:560px;background:#fff;border:1px solid #e1e7ef;border-radius:12px">
<tr><td style="padding:22px;border-bottom:1px solid #e1e7ef"><img src="cid:{LOGO_CID}" alt="DocsBee logo" width="44" height="44" style="vertical-align:middle;margin-right:10px"><strong style="font-size:21px;vertical-align:middle;color:#19263d">{brand}</strong></td></tr>
<tr><td style="padding:24px;line-height:1.65"><h1 style="font-size:21px;margin:0 0 16px">Your DocsBee registration expires soon</h1><p>Hello {safe_admin},</p><p>Your registration for <strong>{safe_organization}</strong> is awaiting email verification.</p><p>Please verify your email address before <strong>{safe_expiration}</strong> to complete your DocsBee registration.</p><p>If your email address is not verified before the deadline, your organization name reservation will expire and you will need to register again.</p><p><a href="{safe_url}" style="display:inline-block;background:#2447b7;color:#fff;padding:11px 18px;border-radius:7px;text-decoration:none">Continue registration</a></p><p>Thank you,<br>The {brand} Team</p></td></tr></table></td></tr></table></body></html>'''
        notice = (subject, body, html)
        provider = settings.email_provider.strip().lower()
        if provider == "mailjet":
            EmailProvider._send_using_mailjet(to_email, "", notice=notice)
        elif provider == "smtp":
            EmailProvider._send_using_gmail(to_email, "", notice=notice)
        else:
            raise RuntimeError("Unsupported email provider")

    @staticmethod
    def send_otp(to_email: str, otp: str) -> None:
        provider = settings.email_provider.strip().lower()

        if provider == "mailjet":
            EmailProvider._send_using_mailjet(to_email, otp)
        elif provider == "smtp":
            EmailProvider._send_using_gmail(to_email, otp)
        else:
            raise RuntimeError(
                f"Unsupported email provider: {provider}"
            )

    @staticmethod
    def send_security_alert(to_email: str, label: str, event_time: str) -> None:
        brand = settings.email_brand_name
        subject = f"{brand} security alert: {label}"
        body = f"Hello,\n\n{label} on your account at {event_time}.\n\nIf you did not perform this action, recover your account and review active sessions.\n\nRegards,\n{brand} Team"
        html = f'<html><body style="font-family:Arial;color:#19263d"><img src="cid:{LOGO_CID}" width="44" height="44" alt=""><h1>{escape(brand)} security alert</h1><h2>{escape(label)}</h2><p>{escape(event_time)}</p><p>If you did not perform this action, recover your account and review active sessions.</p></body></html>'
        notice = (subject, body, html)
        provider = settings.email_provider.strip().lower()
        if provider == "mailjet":
            EmailProvider._send_using_mailjet(to_email, "", notice=notice)
        elif provider == "smtp":
            EmailProvider._send_using_gmail(to_email, "", notice=notice)
        else:
            raise RuntimeError("Unsupported email provider")

    @staticmethod
    def _send_using_mailjet(to_email: str, otp: str, notice=None) -> None:
        missing_settings = [
            env_name
            for env_name, value in (
                ("MAILJET_APIKEY_PUBLIC", settings.mailjet_apikey_public),
                ("MAILJET_APIKEY_PRIVATE", settings.mailjet_apikey_private),
                ("MAILJET_SENDER_EMAIL", settings.mailjet_sender_email),
            )
            if not value or not value.strip()
        ]
        if missing_settings:
            raise RuntimeError(
                "Mailjet configuration is incomplete; missing Render environment "
                "variable(s): " + ", ".join(missing_settings)
            )

        payload = {
            "Messages": [
                {
                    "From": {
                        "Email": settings.mailjet_sender_email,
                        "Name": f"{settings.email_brand_name} Team",
                    },
                    "To": [
                        {
                            "Email": to_email,
                        }
                    ],
                    "Subject": f"Your {settings.email_brand_name} verification code",
                    "TextPart": f"""Hello,

Your {settings.email_brand_name} verification code is: {otp}

This code expires in {otp_expiry_label()}.
Do not share this code with anyone.

If you did not request this code, you can ignore this email.

Regards,
{settings.email_brand_name} Team
""",
                }
            ]
        }

        payload['Messages'][0]['HTMLPart'] = _otp_html(otp)
        if notice:
            payload['Messages'][0].update(Subject=notice[0], TextPart=notice[1], HTMLPart=notice[2])
        logo = _logo_bytes()
        if logo:
            payload['Messages'][0]['InlinedAttachments'] = [{
                'ContentType': 'image/png', 'Filename': 'docsbee-logo.png',
                'ContentID': LOGO_CID, 'Base64Content': base64.b64encode(logo).decode('ascii'),
            }]

        try:
            response = requests.post(
                "https://api.mailjet.com/v3.1/send",
                auth=(
                    settings.mailjet_apikey_public,
                    settings.mailjet_apikey_private,
                ),
                json=payload,
                timeout=15,
            )

            if not response.ok:
                # Mailjet's response body contains the useful diagnostic
                # (for example invalid API key or sender authorization).
                # Never log request headers, API keys, or OTP contents.
                logger.error(
                    "Mailjet rejected email: status=%s",
                    response.status_code,
                )
                response.raise_for_status()

            result = response.json()
            messages = result.get("Messages", [])

            if not messages or messages[0].get("Status") != "success":
                raise RuntimeError("Mailjet did not accept the email")

        except requests.RequestException as exc:
            raise RuntimeError("Mailjet email delivery request failed") from exc

    @staticmethod
    def _send_using_gmail(to_email: str, otp: str, notice=None) -> None:
        if not settings.gmail_address or not settings.gmail_app_password:
            raise RuntimeError("Gmail SMTP is not configured")

        message = EmailMessage()
        message["Subject"] = f"Your {settings.email_brand_name} verification code"
        message["From"] = Address(display_name=f"{settings.email_brand_name} Team", addr_spec=settings.gmail_address.strip())
        message["To"] = to_email

        message.set_content(
            f"""Hello,

Your {settings.email_brand_name} verification code is: {otp}

This code expires in {otp_expiry_label()}.
Do not share this code with anyone.

If you did not request this code, you can ignore this email.

Regards,
{settings.email_brand_name} Team
"""
        )

        if notice:
            message.replace_header('Subject', notice[0])
            message.set_content(notice[1])
        message.add_alternative(notice[2] if notice else _otp_html(otp), subtype='html')
        logo = _logo_bytes()
        if logo:
            message.get_payload()[-1].add_related(logo, maintype='image', subtype='png', cid=f'<{LOGO_CID}>', disposition='inline', filename='docsbee-logo.png')

        if settings.smtp_port == 465:
            with smtplib.SMTP_SSL(
                settings.smtp_host,
                settings.smtp_port,
                timeout=15,
            ) as smtp:
                smtp.login(
                    settings.gmail_address,
                    settings.gmail_app_password,
                )
                smtp.send_message(message)
        else:
            with smtplib.SMTP(
                settings.smtp_host,
                settings.smtp_port,
                timeout=15,
            ) as smtp:
                smtp.ehlo()
                smtp.starttls()
                smtp.ehlo()
                smtp.login(
                    settings.gmail_address,
                    settings.gmail_app_password,
                )
                smtp.send_message(message)
