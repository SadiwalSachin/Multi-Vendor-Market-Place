from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, DateTime
from sqlmodel import Field, Relationship

from app.models.enums import PaymentMethod, PaymentStatus, pg_enum
from app.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from app.models.order import Order


class Payment(TimestampMixin, table=True):
    """A payment attempt for a parent order; failed attempts and retries are all kept."""

    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint("amount >= 0", name="amount_non_negative"),
        CheckConstraint("status <> 'SUCCESS' OR paid_at IS NOT NULL", name="paid_at_on_success"),
    )

    id: int | None = Field(default=None, primary_key=True, sa_type=BigInteger)
    order_id: int = Field(
        sa_type=BigInteger, foreign_key="orders.id", ondelete="RESTRICT", index=True
    )
    amount: Decimal = Field(max_digits=12, decimal_places=2)
    payment_method: PaymentMethod = Field(sa_type=pg_enum(PaymentMethod, "payment_method"))
    # Gateway's transaction id; UNIQUE still allows many NULLs (attempts without one).
    payment_reference: str | None = Field(default=None, max_length=255, unique=True)
    status: PaymentStatus = Field(
        default=PaymentStatus.PENDING,
        sa_type=pg_enum(PaymentStatus, "payment_status"),
        sa_column_kwargs={"server_default": PaymentStatus.PENDING.value},
    )
    paid_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))

    order: "Order" = Relationship(
        back_populates="payments", sa_relationship_kwargs={"lazy": "raise_on_sql"}
    )
