"""Request/response schemas for /auth endpoints.

Passwords use the ``Password`` type, which is never whitespace-stripped.
``extra="forbid"`` makes any unexpected field (role, is_active, is_email_verified, ...)
a 422 instead of being silently ignored, so clients learn they cannot set them.
"""

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.schemas.user import PHONE_PATTERN, Password, UserRead


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class RegisterCustomerRequest(_Strict):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr = Field(max_length=255)
    password: Password  # never stripped (see schemas/user.py)
    phone: str | None = Field(default=None, pattern=PHONE_PATTERN)
    default_shipping_address: str | None = Field(default=None, min_length=1, max_length=1000)


class RegisterCustomerResponse(BaseModel):
    message: str
    user: UserRead


class VerifyEmailRequest(_Strict):
    token: str = Field(min_length=1, max_length=256)


class ResendVerificationRequest(_Strict):
    email: EmailStr = Field(max_length=255)


class MessageResponse(BaseModel):
    message: str


class LoginRequest(_Strict):
    email: EmailStr = Field(max_length=255)
    # No policy check at login: old accounts may predate the current rules.
    password: Password


class AccessTokenResponse(BaseModel):
    """The access token goes in the body; the refresh token only in the HttpOnly cookie."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int  # seconds


class LoginResponse(AccessTokenResponse):
    user: UserRead


class ForgotPasswordRequest(_Strict):
    email: EmailStr = Field(max_length=255)


class ResetPasswordRequest(_Strict):
    token: str = Field(min_length=1, max_length=256)
    new_password: Password
