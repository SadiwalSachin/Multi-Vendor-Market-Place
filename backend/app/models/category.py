from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, CheckConstraint, Text, UniqueConstraint
from sqlmodel import Field, Relationship

from app.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from app.models.product import Product


class Category(TimestampMixin, table=True):
    """Catalogue category; parent_id builds a tree (Electronics > Phones > ...)."""

    __tablename__ = "categories"
    __table_args__ = (
        # Sibling names must be unique. NULLS NOT DISTINCT (PostgreSQL 15+) makes this
        # apply to top-level categories too, where parent_id IS NULL.
        UniqueConstraint("parent_id", "name", postgresql_nulls_not_distinct=True),
        CheckConstraint("parent_id IS NULL OR parent_id <> id", name="not_own_parent"),
    )

    id: int | None = Field(default=None, primary_key=True, sa_type=BigInteger)
    name: str = Field(max_length=120)
    description: str | None = Field(default=None, sa_type=Text)
    parent_id: int | None = Field(
        default=None,
        sa_type=BigInteger,
        foreign_key="categories.id",
        ondelete="RESTRICT",
        index=True,
    )

    # Self-referencing relationship: remote_side marks "id" as the parent's side.
    parent: Optional["Category"] = Relationship(
        back_populates="children",
        sa_relationship_kwargs={"remote_side": "Category.id", "lazy": "raise_on_sql"},
    )
    children: list["Category"] = Relationship(
        back_populates="parent", sa_relationship_kwargs={"lazy": "raise_on_sql"}
    )
    products: list["Product"] = Relationship(
        back_populates="category", sa_relationship_kwargs={"lazy": "raise_on_sql"}
    )
