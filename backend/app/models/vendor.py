from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Index, Text, text
from sqlmodel import Field, Relationship

from app.models.enums import VendorStatus, pg_enum
from app.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from app.models.settlement import Settlement
    from app.models.user import User
    from app.models.vendor_application_history import VendorApplicationHistory
    from app.models.vendor_order import VendorOrder
    from app.models.vendor_product import VendorProduct

# Indian GSTIN: 2-digit state code, 10-char PAN, entity number, "Z", checksum character.
GSTIN_PATTERN = r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$"


class Vendor(TimestampMixin, table=True):
    """Business profile of a seller; must be APPROVED by an admin before selling.

    Lifecycle: PENDING -> APPROVED, or PENDING -> REJECTED -> (resubmit) PENDING.
    The CHECKs below make the review metadata match the status, so no code path can
    leave e.g. an APPROVED row without an approver.
    """

    __tablename__ = "vendors"
    __table_args__ = (
        CheckConstraint(
            f"gst_number IS NULL OR gst_number ~ '{GSTIN_PATTERN}'", name="gstin_format"
        ),
        CheckConstraint("btrim(shop_name) <> ''", name="shop_name_not_blank"),
        CheckConstraint("btrim(business_address) <> ''", name="business_address_not_blank"),
        CheckConstraint(
            "(status = 'APPROVED') = (approved_at IS NOT NULL AND approved_by IS NOT NULL)",
            name="approval_metadata_matches_status",
        ),
        CheckConstraint(
            "(status = 'REJECTED') = (rejected_at IS NOT NULL AND rejected_by IS NOT NULL"
            " AND rejection_reason IS NOT NULL)",
            name="rejection_metadata_matches_status",
        ),
        # Admin list: filter by status, newest activity first.
        Index("ix_vendors_status_updated_at", "status", text("updated_at DESC")),
        # Admin search uses ILIKE '%term%', which a B-tree can't serve; trigrams can.
        Index(
            "ix_vendors_shop_name_trgm",
            "shop_name",
            postgresql_using="gin",
            postgresql_ops={"shop_name": "gin_trgm_ops"},
        ),
    )

    id: int | None = Field(default=None, primary_key=True, sa_type=BigInteger)
    # UNIQUE makes Users -> Vendors a 1 : 0..1 relationship.
    user_id: int = Field(
        sa_type=BigInteger, foreign_key="users.id", ondelete="RESTRICT", unique=True
    )
    shop_name: str = Field(max_length=160)
    business_address: str = Field(sa_type=Text)
    # Optional; stored upper-case. UNIQUE allows many NULLs in PostgreSQL.
    gst_number: str | None = Field(default=None, max_length=30, unique=True)
    status: VendorStatus = Field(
        default=VendorStatus.PENDING,
        sa_type=pg_enum(VendorStatus, "vendor_status"),
        sa_column_kwargs={"server_default": VendorStatus.PENDING.value},
    )
    # Current review decision. Earlier decisions live in vendor_application_history.
    rejection_reason: str | None = Field(default=None, sa_type=Text)
    approved_by: int | None = Field(
        default=None, sa_type=BigInteger, foreign_key="users.id", ondelete="RESTRICT"
    )
    approved_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))
    rejected_by: int | None = Field(
        default=None, sa_type=BigInteger, foreign_key="users.id", ondelete="RESTRICT"
    )
    rejected_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))

    # Three FKs point at users now, so the owner relationship must say which one it uses.
    user: "User" = Relationship(
        back_populates="vendor",
        sa_relationship_kwargs={"lazy": "raise_on_sql", "foreign_keys": "[Vendor.user_id]"},
    )
    history: list["VendorApplicationHistory"] = Relationship(
        back_populates="vendor",
        sa_relationship_kwargs={"lazy": "raise_on_sql", "passive_deletes": True},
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
