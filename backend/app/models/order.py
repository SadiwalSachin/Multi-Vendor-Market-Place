from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, Text
from sqlmodel import Field, Relationship

from app.models.enums import OrderStatus, pg_enum
from app.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from app.models.payment import Payment
    from app.models.user import User
    from app.models.vendor_order import VendorOrder


class Order(TimestampMixin, table=True):
    """Customer-level order header created by one checkout (the parent order)."""

    __tablename__ = "orders"
    __table_args__ = (CheckConstraint("total_amount >= 0", name="total_amount_non_negative"),)

    id: int | None = Field(default=None, primary_key=True, sa_type=BigInteger)
    user_id: int = Field(
        sa_type=BigInteger, foreign_key="users.id", ondelete="RESTRICT", index=True
    )
    total_amount: Decimal = Field(max_digits=12, decimal_places=2)
    status: OrderStatus = Field(
        default=OrderStatus.PENDING,
        sa_type=pg_enum(OrderStatus, "order_status"),
        sa_column_kwargs={"server_default": OrderStatus.PENDING.value},
    )
    # Snapshot: stays historically correct if the customer's saved address changes.
    shipping_address: str = Field(sa_type=Text)

    user: "User" = Relationship(
        back_populates="orders", sa_relationship_kwargs={"lazy": "raise_on_sql"}
    )
    vendor_orders: list["VendorOrder"] = Relationship(
        back_populates="order",
        sa_relationship_kwargs={"lazy": "raise_on_sql", "passive_deletes": True},
    )
    payments: list["Payment"] = Relationship(
        back_populates="order", sa_relationship_kwargs={"lazy": "raise_on_sql"}
    )
