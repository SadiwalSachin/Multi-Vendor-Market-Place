from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint
from sqlmodel import Field, Relationship

from app.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from app.models.vendor_order import VendorOrder
    from app.models.vendor_product import VendorProduct


class OrderItem(TimestampMixin, table=True):
    """A purchased line. No order_id: the parent order is reached via vendor_orders."""

    __tablename__ = "order_items"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("unit_price >= 0", name="unit_price_non_negative"),
        CheckConstraint("subtotal = quantity * unit_price", name="subtotal_matches"),
    )

    id: int | None = Field(default=None, primary_key=True, sa_type=BigInteger)
    vendor_order_id: int = Field(
        sa_type=BigInteger, foreign_key="vendor_orders.id", ondelete="CASCADE", index=True
    )
    # RESTRICT: a listing that has been sold can be deactivated, never deleted.
    vendor_product_id: int = Field(
        sa_type=BigInteger, foreign_key="vendor_products.id", ondelete="RESTRICT", index=True
    )
    quantity: int
    # Snapshot of the price at purchase time; later price changes don't rewrite history.
    unit_price: Decimal = Field(max_digits=12, decimal_places=2)
    subtotal: Decimal = Field(max_digits=12, decimal_places=2)

    vendor_order: "VendorOrder" = Relationship(
        back_populates="items", sa_relationship_kwargs={"lazy": "raise_on_sql"}
    )
    # One-way: a listing doesn't need a list of every item ever sold.
    vendor_product: "VendorProduct" = Relationship(sa_relationship_kwargs={"lazy": "raise_on_sql"})
