from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint
from sqlmodel import Field, Relationship

from app.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from app.models.vendor_order import VendorOrder


class Commission(TimestampMixin, table=True):
    """Platform commission for one vendor order, stored as a calculated snapshot."""

    __tablename__ = "commissions"
    __table_args__ = (
        CheckConstraint("commission_rate >= 0 AND commission_rate <= 100", name="rate_range"),
        CheckConstraint("commission_amount >= 0", name="amount_non_negative"),
    )

    id: int | None = Field(default=None, primary_key=True, sa_type=BigInteger)
    # UNIQUE: one commission record per vendor order (1 : 0..1).
    vendor_order_id: int = Field(
        sa_type=BigInteger, foreign_key="vendor_orders.id", ondelete="RESTRICT", unique=True
    )
    # Percentage used at calculation time, e.g. 12.50 means 12.5 %.
    commission_rate: Decimal = Field(max_digits=5, decimal_places=2)
    commission_amount: Decimal = Field(max_digits=12, decimal_places=2)

    vendor_order: "VendorOrder" = Relationship(
        back_populates="commission", sa_relationship_kwargs={"lazy": "raise_on_sql"}
    )
