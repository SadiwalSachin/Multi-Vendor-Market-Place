"""SQLModel table models.

Every model is imported here so that importing ``app.models`` registers all
tables on ``SQLModel.metadata`` (used by Alembic autogenerate).
"""

from sqlmodel import SQLModel

# Must be set BEFORE any table class is defined: names are assigned when
# constraints attach to their table. Predictable names let Alembic alter/drop them.
SQLModel.metadata.naming_convention = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

from app.models.category import Category  # noqa: E402
from app.models.commission import Commission  # noqa: E402
from app.models.email_verification_token import EmailVerificationToken  # noqa: E402
from app.models.enums import (  # noqa: E402
    OrderStatus,
    PaymentMethod,
    PaymentStatus,
    SettlementStatus,
    UserRole,
    VendorOrderStatus,
    VendorStatus,
)
from app.models.order import Order  # noqa: E402
from app.models.order_item import OrderItem  # noqa: E402
from app.models.password_reset_token import PasswordResetToken  # noqa: E402
from app.models.payment import Payment  # noqa: E402
from app.models.product import Product  # noqa: E402
from app.models.refresh_token import RefreshToken  # noqa: E402
from app.models.settlement import Settlement  # noqa: E402
from app.models.user import User  # noqa: E402
from app.models.vendor import Vendor  # noqa: E402
from app.models.vendor_application_history import VendorApplicationHistory  # noqa: E402
from app.models.vendor_order import VendorOrder  # noqa: E402
from app.models.vendor_product import VendorProduct  # noqa: E402

__all__ = [
    "Category",
    "Commission",
    "EmailVerificationToken",
    "Order",
    "OrderItem",
    "OrderStatus",
    "PasswordResetToken",
    "Payment",
    "PaymentMethod",
    "PaymentStatus",
    "Product",
    "RefreshToken",
    "Settlement",
    "SettlementStatus",
    "User",
    "UserRole",
    "Vendor",
    "VendorApplicationHistory",
    "VendorOrder",
    "VendorOrderStatus",
    "VendorProduct",
    "VendorStatus",
]
