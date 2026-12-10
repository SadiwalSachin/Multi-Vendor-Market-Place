from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, Index, Text
from sqlmodel import Field, Relationship

from app.models.enums import VendorStatus, pg_enum
from app.models.mixins import CreatedAtMixin

if TYPE_CHECKING:
    from app.models.vendor import Vendor


class VendorApplicationHistory(CreatedAtMixin, table=True):
    """Append-only log of every status change of a vendor application.

    One row per transition, written in the same transaction as the change itself:
    submit (NULL -> PENDING), reject, resubmit (REJECTED -> PENDING), approve.
    Rows are never updated, so earlier rejection reasons survive a resubmission.
    """

    __tablename__ = "vendor_application_history"
    __table_args__ = (
        CheckConstraint("previous_status IS DISTINCT FROM new_status", name="status_changes"),
        Index("ix_vendor_application_history_vendor_id_created_at", "vendor_id", "created_at"),
    )

    id: int | None = Field(default=None, primary_key=True, sa_type=BigInteger)
    # CASCADE: the history belongs to its application.
    vendor_id: int = Field(sa_type=BigInteger, foreign_key="vendors.id", ondelete="CASCADE")
    # NULL only for the first submission.
    previous_status: VendorStatus | None = Field(
        default=None, sa_type=pg_enum(VendorStatus, "vendor_status")
    )
    new_status: VendorStatus = Field(sa_type=pg_enum(VendorStatus, "vendor_status"))
    # The rejection reason (or a future review note); NULL otherwise.
    reason: str | None = Field(default=None, sa_type=Text)
    # Who made the change: the vendor (submit, resubmit) or an admin (approve, reject).
    # RESTRICT: an audit trail must not lose its actors.
    changed_by: int = Field(sa_type=BigInteger, foreign_key="users.id", ondelete="RESTRICT")

    vendor: "Vendor" = Relationship(
        back_populates="history", sa_relationship_kwargs={"lazy": "raise_on_sql"}
    )
