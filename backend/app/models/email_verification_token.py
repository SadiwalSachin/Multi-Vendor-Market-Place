from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Index, text
from sqlmodel import Field, Relationship

from app.models.mixins import CreatedAtMixin

if TYPE_CHECKING:
    from app.models.user import User


class EmailVerificationToken(CreatedAtMixin, table=True):
    """A single-use token that proves a user controls their email address.

    Same design as PasswordResetToken: only the SHA-256 hash is stored, it expires,
    and consuming it sets used_at. Valid while ``used_at IS NULL AND expires_at > now()``.
    """

    __tablename__ = "email_verification_tokens"
    __table_args__ = (
        CheckConstraint("expires_at > created_at", name="expires_after_created"),
        CheckConstraint("used_at IS NULL OR used_at >= created_at", name="used_after_created"),
        # At most one unused token per user: the database enforces "only one active
        # token". The service deletes older unused tokens before issuing a new one.
        Index(
            "uq_email_verification_tokens_user_id_unused",
            "user_id",
            unique=True,
            postgresql_where=text("used_at IS NULL"),
        ),
    )

    id: int | None = Field(default=None, primary_key=True, sa_type=BigInteger)
    user_id: int = Field(sa_type=BigInteger, foreign_key="users.id", ondelete="CASCADE", index=True)
    # Hex SHA-256 of the raw token (64 chars). UNIQUE gives the lookup index.
    token_hash: str = Field(max_length=64, unique=True)
    expires_at: datetime = Field(sa_type=DateTime(timezone=True))
    used_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))

    user: "User" = Relationship(
        back_populates="email_verification_tokens",
        sa_relationship_kwargs={"lazy": "raise_on_sql"},
    )
