from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, UniqueConstraint, true
from sqlmodel import Field, Relationship

from app.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from app.models.product import Product
    from app.models.vendor import Vendor


class VendorProduct(TimestampMixin, table=True):
    """A vendor's offer for a catalogue product: its own price and stock.

    Junction table of the Vendors <-> Products many-to-many relationship.
    """

    __tablename__ = "vendor_products"
    __table_args__ = (
        # One offer per vendor per product. Its index (vendor_id, product_id) also
        # serves "all offers of vendor X", so vendor_id needs no separate index.
        UniqueConstraint("vendor_id", "product_id"),
        CheckConstraint("selling_price >= 0", name="selling_price_non_negative"),
        CheckConstraint("quantity >= 0", name="quantity_non_negative"),
    )

    id: int | None = Field(default=None, primary_key=True, sa_type=BigInteger)
    vendor_id: int = Field(sa_type=BigInteger, foreign_key="vendors.id", ondelete="RESTRICT")
    product_id: int = Field(
        sa_type=BigInteger, foreign_key="products.id", ondelete="RESTRICT", index=True
    )
    selling_price: Decimal = Field(max_digits=12, decimal_places=2)
    quantity: int = Field(default=0, sa_column_kwargs={"server_default": "0"})
    is_active: bool = Field(default=True, sa_column_kwargs={"server_default": true()})

    vendor: "Vendor" = Relationship(
        back_populates="vendor_products", sa_relationship_kwargs={"lazy": "raise_on_sql"}
    )
    product: "Product" = Relationship(
        back_populates="vendor_products", sa_relationship_kwargs={"lazy": "raise_on_sql"}
    )
