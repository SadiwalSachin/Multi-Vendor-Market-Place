"""User schemas. ``UserRead`` is the only shape in which a user ever leaves the API."""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.models.enums import UserRole

# E.164: "+", country code (no leading 0), 8-15 digits in total. Same rule as the DB CHECK.
PHONE_PATTERN = r"^\+[1-9][0-9]{7,14}$"

# Passwords are used exactly as typed: never whitespace-stripped, even in models that
# strip other strings. The length policy lives in core/security.py; 1024 only stops
# absurd payloads before any hashing work.
Password = Annotated[str, StringConstraints(strip_whitespace=False, min_length=1, max_length=1024)]


class UserRead(BaseModel):
    """The current user's own profile. Deliberately has no password_hash or token fields."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    email: str
    role: UserRole
    is_active: bool
    is_email_verified: bool
    phone: str | None
    default_shipping_address: str | None
    created_at: datetime


class UpdateProfileRequest(BaseModel):
    """PATCH semantics: only the fields sent are changed. ``null`` clears phone or
    address; name can't be cleared. Email, role and status are not editable here
    (unknown fields are a 422)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=120)
    phone: str | None = Field(default=None, pattern=PHONE_PATTERN)
    default_shipping_address: str | None = Field(default=None, min_length=1, max_length=1000)

    @model_validator(mode="after")
    def _check(self) -> "UpdateProfileRequest":
        if not self.model_fields_set:
            raise ValueError("Send at least one field to update")
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("name cannot be null")
        return self


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: Password
    new_password: Password
