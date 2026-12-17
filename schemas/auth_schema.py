from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, SecretStr


class LoginRequest(BaseModel):

    email: EmailStr
    password: SecretStr


class LoginResponse(BaseModel):

    requires_2fa: bool = Field(default=False, description="True when a verification code is required before tokens are issued.")

    access_token: str | None = Field(default=None, description="Bearer token after sign-in; null while awaiting verification.", examples=["<access-token>"])
    refresh_token: str | None = Field(default=None, description="Legacy refresh token only; managed browsers receive a cookie instead.", examples=["<refresh-token>"])

    challenge_id: UUID | None = Field(default=None, description="Supply this identifier with the verification code when requires_2fa is true.")

    message: str | None = None

    token_type: str = "bearer"


class VerifyLoginOTPRequest(BaseModel):

    challenge_id: UUID
    otp: str


class RefreshTokenRequest(BaseModel):

    refresh_token: str