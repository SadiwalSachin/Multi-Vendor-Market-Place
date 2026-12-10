from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Text
from sqlmodel import Field, Relationship

from app.models.enums import VendorStatus, pg_enum
from app.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from app.models.settlement import Settlement
    from app.models.user import User
    from app.models.vendor_order import VendorOrder
    from app.models.vendor_product import VendorProduct


class Vendor(TimestampMixin, table=True):
    """Business profile of a seller; must be APPROVED by an admin before selling."""

    __tablename__ = "vendors"

    id: int | None = Field(default=None, primary_key=True, sa_type=BigInteger)
    # UNIQUE makes Users -> Vendors a 1 : 0..1 relationship.
    user_id: int = Field(
        sa_type=BigInteger, foreign_key="users.id", ondelete="RESTRICT", unique=True
    )
    shop_name: str = Field(max_length=160)
    business_address: str = Field(sa_type=Text)
    gst_number: str | None = Field(default=None, max_length=30)
    status: VendorStatus = Field(
        default=VendorStatus.PENDING,
        sa_type=pg_enum(VendorStatus, "vendor_status"),
        sa_column_kwargs={"server_default": VendorStatus.PENDING.value},
    )

    user: "User" = Relationship(
        back_populates="vendor", sa_relationship_kwargs={"lazy": "raise_on_sql"}
    )
    vendor_products: list["VendorProduct"] = Relationship(
        back_populates="vendor", sa_relationship_kwargs={"lazy": "raise_on_sql"}
    )
    vendor_orders: list["VendorOrder"] = Relationship(
        back_populates="vendor", sa_relationship_kwargs={"lazy": "raise_on_sql"}
    )
    settlements: list["Settlement"] = Relationship(
        back_populates="vendor", sa_relationship_kwargs={"lazy": "raise_on_sql"}
    )
