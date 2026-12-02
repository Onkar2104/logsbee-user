"""Exercise branded OTP emails without sending any network requests."""
from unittest.mock import MagicMock


def test_otp_email_branding(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "test-only-not-a-production-secret")
    from providers import email_provider as provider

    config = provider.settings
    monkeypatch.setattr(config, "email_brand_name", "DocsBee")
    monkeypatch.setattr(config, "mailjet_apikey_public", "test-key")
    monkeypatch.setattr(config, "mailjet_apikey_private", "test-key")
    monkeypatch.setattr(config, "mailjet_sender_email", "sender@example.invalid")
    post = MagicMock()
    post.return_value.ok = True
    post.return_value.json.return_value = {"Messages": [{"Status": "success"}]}
    monkeypatch.setattr(provider.requests, "post", post)
    provider.EmailProvider._send_using_mailjet("recipient@example.invalid", "123456")
    message = post.call_args.kwargs["json"]["Messages"][0]
    assert message["From"]["Name"] == "DocsBee Team"
    assert message["Subject"] == "Your DocsBee verification code"
    assert "DocsBee Team" in message["TextPart"]
    assert "123456" in message["TextPart"]
    assert "cid:docsbee-logo" in message["HTMLPart"]
    assert message["InlinedAttachments"][0]["ContentID"] == "docsbee-logo"

    monkeypatch.setattr(config, "gmail_address", "sender@example.invalid")
    monkeypatch.setattr(config, "gmail_app_password", "test-password")
    monkeypatch.setattr(config, "smtp_port", 465)
    smtp_ssl = MagicMock()
    monkeypatch.setattr(provider.smtplib, "SMTP_SSL", smtp_ssl)
    provider.EmailProvider._send_using_gmail("recipient@example.invalid", "123456")
    message = smtp_ssl.return_value.__enter__.return_value.send_message.call_args.args[0]
    assert message["From"].addresses[0].display_name == "DocsBee Team"
    assert message["Subject"] == "Your DocsBee verification code"
    assert "DocsBee Team" in message.get_body(preferencelist=("plain",)).get_content()
    assert "123456" in message.get_body(preferencelist=("plain",)).get_content()

    assert "cid:docsbee-logo" in message.get_body(preferencelist=("html",)).get_content()
    assert any(part.get("Content-ID") == "<docsbee-logo>" and part.get_content_type() == "image/png" for part in message.walk())
