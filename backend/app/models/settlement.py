from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, DateTime
from sqlmodel import Field, Relationship

from app.models.enums import SettlementStatus, pg_enum
from app.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from app.models.vendor import Vendor


class Settlement(TimestampMixin, table=True):
    """A payout to a vendor."""

    __tablename__ = "settlements"
    __table_args__ = (
        CheckConstraint("amount >= 0", name="amount_non_negative"),
        CheckConstraint("status <> 'PAID' OR settled_at IS NOT NULL", name="settled_at_on_paid"),
    )

    id: int | None = Field(default=None, primary_key=True, sa_type=BigInteger)
    vendor_id: int = Field(
        sa_type=BigInteger, foreign_key="vendors.id", ondelete="RESTRICT", index=True
    )
    amount: Decimal = Field(max_digits=12, decimal_places=2)
    status: SettlementStatus = Field(
        default=SettlementStatus.PENDING,
        sa_type=pg_enum(SettlementStatus, "settlement_status"),
        sa_column_kwargs={"server_default": SettlementStatus.PENDING.value},
    )
    transaction_reference: str | None = Field(default=None, max_length=255)
    settled_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))

    vendor: "Vendor" = Relationship(
        back_populates="settlements", sa_relationship_kwargs={"lazy": "raise_on_sql"}
    )
