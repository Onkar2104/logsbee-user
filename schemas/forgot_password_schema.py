from core.password_policy import validate_new_password
from pydantic import BaseModel, EmailStr, Field, SecretStr, model_validator, field_validator


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    email: EmailStr
    otp: str = Field(pattern=r"^[0-9]{6}$")
    new_password: SecretStr = Field(min_length=8, max_length=128)
    _validate_new = field_validator('new_password')(validate_new_password)
    confirm_password: SecretStr = Field(min_length=8, max_length=128)

    @model_validator(mode="after")
    def check_passwords_match(self):
        if (
            self.new_password.get_secret_value()
            != self.confirm_password.get_secret_value()
        ):
            raise ValueError("Passwords do not match.")

        return self