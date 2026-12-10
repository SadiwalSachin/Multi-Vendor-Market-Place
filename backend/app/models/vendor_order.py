from decimal import Decimal
from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, CheckConstraint, UniqueConstraint
from sqlmodel import Field, Relationship

from app.models.enums import VendorOrderStatus, pg_enum
from app.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from app.models.commission import Commission
    from app.models.order import Order
    from app.models.order_item import OrderItem
    from app.models.vendor import Vendor


class VendorOrder(TimestampMixin, table=True):
    """One vendor's portion of a parent order; fulfilled and updated independently."""

    __tablename__ = "vendor_orders"
    __table_args__ = (
        # A vendor appears at most once per parent order. The (order_id, vendor_id)
        # index also covers lookups by order_id alone.
        UniqueConstraint("order_id", "vendor_id"),
        CheckConstraint("subtotal >= 0", name="subtotal_non_negative"),
    )

    id: int | None = Field(default=None, primary_key=True, sa_type=BigInteger)
    # CASCADE: a vendor order cannot exist without its parent order.
    order_id: int = Field(sa_type=BigInteger, foreign_key="orders.id", ondelete="CASCADE")
    vendor_id: int = Field(
        sa_type=BigInteger, foreign_key="vendors.id", ondelete="RESTRICT", index=True
    )
    subtotal: Decimal = Field(max_digits=12, decimal_places=2)
    status: VendorOrderStatus = Field(
        default=VendorOrderStatus.PENDING,
        sa_type=pg_enum(VendorOrderStatus, "vendor_order_status"),
        sa_column_kwargs={"server_default": VendorOrderStatus.PENDING.value},
    )

    order: "Order" = Relationship(
        back_populates="vendor_orders", sa_relationship_kwargs={"lazy": "raise_on_sql"}
    )
    vendor: "Vendor" = Relationship(
        back_populates="vendor_orders", sa_relationship_kwargs={"lazy": "raise_on_sql"}
    )
    items: list["OrderItem"] = Relationship(
        back_populates="vendor_order",
        sa_relationship_kwargs={"lazy": "raise_on_sql", "passive_deletes": True},
    )
    commission: Optional["Commission"] = Relationship(
        back_populates="vendor_order",
        sa_relationship_kwargs={"uselist": False, "lazy": "raise_on_sql"},
    )
