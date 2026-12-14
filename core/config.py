from pydantic import Field
from pydantic_settings import SettingsConfigDict

from core.email_delivery_settings import EmailDeliverySettings


class Settings(EmailDeliverySettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    voicedocs_reminder_service_token: str = ""

    email_provider: str = ""
    email_brand_name: str = "DocsBee"

    gmail_address: str = ""
    gmail_app_password: str = ""
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 465

    mailjet_apikey_public: str = ""
    mailjet_apikey_private: str = ""
    mailjet_sender_email: str = ""

    # meta_access_token: str = ""
    # meta_phone_number_id: str = ""
    # meta_graph_api_version: str = ""
    # whatsapp_otp_template_name: str = ""
    # whatsapp_otp_language: str = "en_US"

    otp_hash_secret: str = ""
    otp_expiry_seconds: int = Field(default=300, gt=0)
    otp_resend_cooldown_seconds: int = Field(default=60, gt=0)
    otp_max_attempts: int = Field(default=5, gt=0)
    otp_max_sends_per_hour: int = Field(default=5, gt=0)

    jwt_secret_key: str
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 7

    # Enable only after same-site browser cookie deployment is verified.
    security_browser_sessions_enabled: bool = False
    security_cookie_secure: bool = True
    security_cookie_path: str = "/identity-api/auth/session"
    security_legacy_tokens_enabled: bool = True
    security_allowed_origins: str = ""
    security_activity_retention_days: int = Field(default=90, gt=0)
    security_notification_worker_enabled: bool = False
    registration_reservation_hours: int = Field(default=24, gt=0)
    registration_cleanup_enabled: bool = False
    registration_expiration_reminder_enabled: bool = False
    registration_expiration_reminder_minutes: int = Field(default=60, gt=0)
    frontend_app_url: str = ""

    # Comma-separated browser origins allowed to call this API.
    cors_origins: str = ""


settings = Settings()
