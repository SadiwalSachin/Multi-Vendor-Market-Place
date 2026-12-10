"""Response schemas for user data. Only fields listed here can ever leave the API."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.models.enums import UserRole

# E.164: "+", country code (no leading 0), 8-15 digits in total. Same rule as the DB CHECK.
PHONE_PATTERN = r"^\+[1-9][0-9]{7,14}$"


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
