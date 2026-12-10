from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Text
from sqlmodel import Field, Relationship

from app.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from app.models.category import Category
    from app.models.vendor_product import VendorProduct


class Product(TimestampMixin, table=True):
    """Shared catalogue identity of an item; prices/stock live in vendor_products."""

    __tablename__ = "products"

    id: int | None = Field(default=None, primary_key=True, sa_type=BigInteger)
    name: str = Field(max_length=200)
    description: str | None = Field(default=None, sa_type=Text)
    brand: str | None = Field(default=None, max_length=120)
    category_id: int = Field(
        sa_type=BigInteger, foreign_key="categories.id", ondelete="RESTRICT", index=True
    )
    image_url: str | None = Field(default=None, sa_type=Text)

    category: "Category" = Relationship(
        back_populates="products", sa_relationship_kwargs={"lazy": "raise_on_sql"}
    )
    vendor_products: list["VendorProduct"] = Relationship(
        back_populates="product", sa_relationship_kwargs={"lazy": "raise_on_sql"}
    )
