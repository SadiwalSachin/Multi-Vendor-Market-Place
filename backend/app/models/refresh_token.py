import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Uuid
from sqlmodel import Field, Relationship

from app.models.mixins import CreatedAtMixin

if TYPE_CHECKING:
    from app.models.user import User


class RefreshToken(CreatedAtMixin, table=True):
    """A long-lived refresh token issued at login; only its SHA-256 hash is stored.

    The raw token is returned to the client once and never persisted, so a database
    leak does not expose usable tokens. Rows are written once and only ``revoked_at``
    changes later, hence no updated_at.
    """

    __tablename__ = "refresh_tokens"
    __table_args__ = (CheckConstraint("expires_at > created_at", name="expires_after_created"),)

    id: int | None = Field(default=None, primary_key=True, sa_type=BigInteger)
    # CASCADE: tokens are owned by the user and are meaningless without them.
    # Indexed for "revoke every session of this user" (logout everywhere).
    user_id: int = Field(sa_type=BigInteger, foreign_key="users.id", ondelete="CASCADE", index=True)
    # Hex SHA-256 of the raw token (64 chars). UNIQUE gives the lookup index used on
    # every /auth/refresh call.
    token_hash: str = Field(max_length=64, unique=True)
    # Every login starts a new family; each rotation keeps the family id. If an
    # already-rotated token is presented again (reuse = likely theft), the whole
    # family is revoked. Indexed for that "revoke family" update.
    token_family_id: uuid.UUID = Field(sa_type=Uuid, index=True)
    expires_at: datetime = Field(sa_type=DateTime(timezone=True))
    # NULL = still usable (if not expired). Set on logout or rotation.
    revoked_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))

    user: "User" = Relationship(
        back_populates="refresh_tokens", sa_relationship_kwargs={"lazy": "raise_on_sql"}
    )
