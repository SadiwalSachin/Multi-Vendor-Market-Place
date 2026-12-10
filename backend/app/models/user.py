from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, CheckConstraint, Index, Text, false, true
from sqlmodel import Field, Relationship

from app.models.enums import UserRole, pg_enum
from app.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from app.models.email_verification_token import EmailVerificationToken
    from app.models.order import Order
    from app.models.password_reset_token import PasswordResetToken
    from app.models.refresh_token import RefreshToken
    from app.models.vendor import Vendor


class User(TimestampMixin, table=True):
    """Identity and role for every account type (customer, vendor, admin)."""

    __tablename__ = "users"
    __table_args__ = (
        # E.164: "+" then country code and number, 8-15 digits, e.g. +919876543210.
        CheckConstraint(r"phone IS NULL OR phone ~ '^\+[1-9][0-9]{7,14}$'", name="phone_e164"),
        # Trigram indexes for the admin vendor search (ILIKE '%term%' on name / email).
        Index(
            "ix_users_name_trgm",
            "name",
            postgresql_using="gin",
            postgresql_ops={"name": "gin_trgm_ops"},
        ),
        Index(
            "ix_users_email_trgm",
            "email",
            postgresql_using="gin",
            postgresql_ops={"email": "gin_trgm_ops"},
        ),
    )

    id: int | None = Field(default=None, primary_key=True, sa_type=BigInteger)
    name: str = Field(max_length=120)
    # Always stored normalised (trimmed, lower-case) by the service layer.
    email: str = Field(max_length=255, unique=True)
    password_hash: str = Field(sa_type=Text)
    role: UserRole = Field(
        default=UserRole.CUSTOMER,
        sa_type=pg_enum(UserRole, "user_role"),
        sa_column_kwargs={"server_default": UserRole.CUSTOMER.value},
    )
    # Two separate ideas: is_active = may the account operate at all;
    # is_email_verified = has the owner proven they control the email address.
    is_active: bool = Field(default=True, sa_column_kwargs={"server_default": true()})
    is_email_verified: bool = Field(default=False, sa_column_kwargs={"server_default": false()})
    phone: str | None = Field(default=None, max_length=20)
    # Pre-fills checkout; each order still snapshots its own shipping_address.
    default_shipping_address: str | None = Field(default=None, sa_type=Text)

    # 1 : 0..1 — a user may own one vendor profile.
    # vendors also references users through approved_by / rejected_by, so name the FK.
    vendor: Optional["Vendor"] = Relationship(
        back_populates="user",
        sa_relationship_kwargs={
            "uselist": False,
            "lazy": "raise_on_sql",
            "foreign_keys": "[Vendor.user_id]",
        },
    )
    # 1 : many — a customer places many orders.
    orders: list["Order"] = Relationship(
        back_populates="user", sa_relationship_kwargs={"lazy": "raise_on_sql"}
    )
    # 1 : many — one refresh token per logged-in device/session.
    refresh_tokens: list["RefreshToken"] = Relationship(
        back_populates="user",
        sa_relationship_kwargs={"lazy": "raise_on_sql", "passive_deletes": True},
    )
    # 1 : many — every "forgot password" request issues a new single-use token.
    password_reset_tokens: list["PasswordResetToken"] = Relationship(
        back_populates="user",
        sa_relationship_kwargs={"lazy": "raise_on_sql", "passive_deletes": True},
    )
    # 1 : many — registration and every "resend verification" issue a new token.
    email_verification_tokens: list["EmailVerificationToken"] = Relationship(
        back_populates="user",
        sa_relationship_kwargs={"lazy": "raise_on_sql", "passive_deletes": True},
    )
