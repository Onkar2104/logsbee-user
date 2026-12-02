from core.password_policy import validate_new_password
import re
import uuid
from typing import Optional

from pydantic import BaseModel, Field, SecretStr, field_validator


class AccountAdminCreate(BaseModel):
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=255)
    password: SecretStr = Field(min_length=8, max_length=128)
    _validate_password = field_validator('password')(validate_new_password)
    contact: Optional[str] = Field(default=None, max_length=20)


class AccountCreate(BaseModel):
    name: str = Field(min_length=2, max_length=150)
    email: Optional[str] = None
    contact: Optional[str] = Field(default=None, max_length=20)
    address: Optional[str] = None
    admin: AccountAdminCreate


def normalize_registration_contact(value):
    """Validate phone syntax; normalize Indian national numbers."""
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("Enter a valid contact number")
    number = value.strip()
    if not re.fullmatch(r"[+0-9 ()-]+", number):
        raise ValueError("Enter a valid contact number")
    number = re.sub(r"[ ()-]", "", number)
    if re.fullmatch(r"[1-9][0-9]{9}", number):
        number = "+91" + number
    if not re.fullmatch(r"\+[1-9][0-9]{7,14}", number):
        raise ValueError("Use a 10-digit Indian number or an international number with country code")
    if number.startswith("+91") and not re.fullmatch(r"\+91[1-9][0-9]{9}", number):
        raise ValueError("Indian contact numbers must contain 10 digits after +91")
    return number


class RegistrationAdminCreate(AccountAdminCreate):
    contact: str = Field(min_length=9, max_length=20)

    @field_validator("contact", mode="before")
    @classmethod
    def validate_contact(cls, value):
        return normalize_registration_contact(value)


class AccountRegistrationCreate(BaseModel):
    name: str = Field(min_length=2, max_length=150)
    email: str = Field(min_length=3, max_length=255)
    contact: str = Field(min_length=9, max_length=20)
    address: Optional[str] = None
    admin: RegistrationAdminCreate

    @field_validator("contact", mode="before")
    @classmethod
    def validate_contact(cls, value):
        return normalize_registration_contact(value)


class RegistrationResendRequest(BaseModel):
    account_id: uuid.UUID
    verification_type: str = Field(pattern=r"^(account|admin)$")


class AccountEmailVerificationRequest(BaseModel):
    account_id: uuid.UUID
    otp: str = Field(pattern=r"^[0-9]{6}$")


class RegistrationResponse(BaseModel):
    account_id: uuid.UUID
    admin_user_id: uuid.UUID
    email: str
    verification_email_sent: bool
    next_step: str
    message: str


class AccountCreatedResponse(BaseModel):
    account_id: uuid.UUID
    name: str
    admin_user_id: uuid.UUID
    admin_email: str
    message: str
