
import logging
import smtplib
# from email.message import EmailMessage

# from core.config import settings

logger = logging.getLogger(__name__)


# class EmailProvider:

#     @staticmethod
#     def send_otp(to_email: str, otp: str) -> None:
#         if not settings.gmail_address or not settings.gmail_app_password:
#             raise RuntimeError("Gmail SMTP is not configured")

#         message = EmailMessage()
#         message["Subject"] = "Verify your DocsBee email"
#         message["From"] = settings.gmail_address
#         message["To"] = to_email

#         message.set_content(
#             f"""Hello,

# Your DocsBee email verification code is: {otp}

# This code expires in 5 minutes.
# Do not share this code with anyone.

# If you did not request this code, you can ignore this email.

# Regards,
# DocsBee Team
# """
#         )

#         message.add_alternative(_otp_html(otp), subtype='html')
        message.get_payload()[-1].add_related(LOGO_PATH.read_bytes(), maintype='image', subtype='png', cid=f'<{LOGO_CID}>', disposition='inline', filename='docsbee-logo.png')

        if settings.smtp_port == 465:
#             with smtplib.SMTP_SSL(
#                 settings.smtp_host,
#                 settings.smtp_port,
#                 timeout=15,
#             ) as smtp:
#                 smtp.login(
#                     settings.gmail_address,
#                     settings.gmail_app_password,
#                 )
#                 smtp.send_message(message)
#         else:
#             with smtplib.SMTP(
#                 settings.smtp_host,
#                 settings.smtp_port,
#                 timeout=15,
#             ) as smtp:
#                 smtp.ehlo()
#                 smtp.starttls()
#                 smtp.ehlo()
#                 smtp.login(
#                     settings.gmail_address,
#                     settings.gmail_app_password,
#                 )
#                 smtp.send_message(message)



import smtplib
import requests
from email.message import EmailMessage
from email.headerregistry import Address
from pathlib import Path
from html import escape
import base64

from core.config import settings


LOGO_PATH = Path(__file__).resolve().parent / 'assets' / 'docsbee-logo.png'
LOGO_CID = 'docsbee-logo'


def _otp_html(otp):
    brand = escape(settings.email_brand_name)
    return f'''<!doctype html><html lang="en"><body style="margin:0;padding:24px 12px;background:#f5f7fb;font-family:Arial,sans-serif;color:#19263d">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0"><tr><td align="center"><table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:520px;background:#fff;border:1px solid #e1e7ef;border-radius:12px">
<tr><td style="padding:22px;border-bottom:1px solid #e1e7ef"><img src="cid:{LOGO_CID}" alt="DocsBee logo" width="44" height="44" style="vertical-align:middle;margin-right:10px"><strong style="font-size:21px;vertical-align:middle;color:#19263d">{brand}</strong></td></tr>
<tr><td style="padding:24px;line-height:1.65"><h1 style="font-size:21px;margin:0 0 16px">Your {brand} verification code</h1><p>Hello,</p><p>Your verification code is:</p><div style="background:#edf2ff;color:#2447b7;padding:18px;text-align:center;font-size:28px;font-weight:bold;letter-spacing:5px;border-radius:8px">{escape(str(otp))}</div><p>This code expires in 5 minutes. Do not share this code with anyone.</p><p>If you did not request this code, you can ignore this email.</p><p>Regards,<br>{brand} Team</p></td></tr></table></td></tr></table></body></html>'''


class EmailProvider:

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
    def _send_using_mailjet(to_email: str, otp: str) -> None:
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

This code expires in 5 minutes.
Do not share this code with anyone.

If you did not request this code, you can ignore this email.

Regards,
{settings.email_brand_name} Team
""",
                }
            ]
        }

        payload['Messages'][0]['HTMLPart'] = _otp_html(otp)
        payload['Messages'][0]['InlinedAttachments'] = [{
            'ContentType': 'image/png', 'Filename': 'docsbee-logo.png',
            'ContentID': LOGO_CID, 'Base64Content': base64.b64encode(LOGO_PATH.read_bytes()).decode('ascii'),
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
                    "Mailjet rejected OTP email: status=%s response=%s",
                    response.status_code,
                    response.text[:1000],
                )
                response.raise_for_status()

            result = response.json()
            messages = result.get("Messages", [])

            if not messages or messages[0].get("Status") != "success":
                raise RuntimeError("Mailjet did not accept the email")

        except requests.RequestException as exc:
            raise RuntimeError("Mailjet email delivery request failed") from exc

    @staticmethod
    def _send_using_gmail(to_email: str, otp: str) -> None:
        if not settings.gmail_address or not settings.gmail_app_password:
            raise RuntimeError("Gmail SMTP is not configured")

        message = EmailMessage()
        message["Subject"] = f"Your {settings.email_brand_name} verification code"
        message["From"] = Address(display_name=f"{settings.email_brand_name} Team", addr_spec=settings.gmail_address.strip())
        message["To"] = to_email

        message.set_content(
            f"""Hello,

Your {settings.email_brand_name} verification code is: {otp}

This code expires in 5 minutes.
Do not share this code with anyone.

If you did not request this code, you can ignore this email.

Regards,
{settings.email_brand_name} Team
"""
        )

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
