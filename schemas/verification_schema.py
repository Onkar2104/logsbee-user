
from pydantic import BaseModel, Field


class OTPVerifyRequest(BaseModel):
    otp: str = Field(pattern=r"^[0-9]{6}$")

class OTPRequest(BaseModel):
    otp: str | None = Field(
        default=None,
        pattern=r"^[0-9]{6}$"
    )

class VerificationResponse(BaseModel):
    message: str


class OtpSubmissionResponse(VerificationResponse):
    resend_cooldown_seconds: int
    expires_in_seconds: int
    max_attempts: int


class EmailVerificationResponse(VerificationResponse):
    is_email_verified: bool
