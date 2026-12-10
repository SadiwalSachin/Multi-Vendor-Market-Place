from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Index, text
from sqlmodel import Field, Relationship

from app.models.mixins import CreatedAtMixin

if TYPE_CHECKING:
    from app.models.user import User


class PasswordResetToken(CreatedAtMixin, table=True):
    """A single-use, short-lived password-reset token; only its SHA-256 hash is stored.

    The raw token goes out once in the reset link and is never persisted. A token is
    valid while ``used_at IS NULL AND expires_at > now()``; consuming it sets used_at.
    """

    __tablename__ = "password_reset_tokens"
    __table_args__ = (
        CheckConstraint("expires_at > created_at", name="expires_after_created"),
        CheckConstraint("used_at IS NULL OR used_at >= created_at", name="used_after_created"),
        # At most one unused token per user; a new request replaces the old one.
        Index(
            "uq_password_reset_tokens_user_id_unused",
            "user_id",
            unique=True,
            postgresql_where=text("used_at IS NULL"),
        ),
    )

    id: int | None = Field(default=None, primary_key=True, sa_type=BigInteger)
    # CASCADE: reset tokens belong to the user. Indexed to invalidate a user's
    # outstanding tokens when a new one is requested or the password changes.
    user_id: int = Field(sa_type=BigInteger, foreign_key="users.id", ondelete="CASCADE", index=True)
    # Hex SHA-256 of the raw token (64 chars). UNIQUE gives the lookup index.
    token_hash: str = Field(max_length=64, unique=True)
    expires_at: datetime = Field(sa_type=DateTime(timezone=True))
    # NULL until consumed; set once the password has been reset (single use).
    used_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))

    user: "User" = Relationship(
        back_populates="password_reset_tokens", sa_relationship_kwargs={"lazy": "raise_on_sql"}
    )
