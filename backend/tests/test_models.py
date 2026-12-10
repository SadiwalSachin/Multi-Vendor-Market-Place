"""Schema tests: relationships, the multi-vendor order split, and DB constraints.

Every test runs inside a transaction that is rolled back (see ``db_session``).
"""

from decimal import Decimal

import pytest
from sqlalchemy import func, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import selectinload
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models import (
    Category,
    Order,
    OrderItem,
    Product,
    User,
    UserRole,
    Vendor,
    VendorOrder,
    VendorProduct,
    VendorStatus,
)


async def _catalogue(session: AsyncSession) -> dict:
    """Customer, 2 approved vendors, 2 products and 3 vendor offers."""
    customer = User(name="Asha", email="asha@example.com", password_hash="x")
    v1_user = User(name="V1", email="v1@example.com", password_hash="x", role=UserRole.VENDOR)
    v2_user = User(name="V2", email="v2@example.com", password_hash="x", role=UserRole.VENDOR)
    admin = User(name="Admin", email="admin@example.com", password_hash="x", role=UserRole.ADMIN)
    session.add_all([customer, v1_user, v2_user, admin])
    await session.flush()  # assigns ids
    # An APPROVED vendor must record who approved it and when (CHECK constraint).
    approved = {"status": VendorStatus.APPROVED, "approved_by": admin.id, "approved_at": func.now()}

    v1 = Vendor(
        user_id=v1_user.id,
        shop_name="Shop One",
        business_address="Pune",
        **approved,
    )
    v2 = Vendor(
        user_id=v2_user.id,
        shop_name="Shop Two",
        business_address="Delhi",
        **approved,
    )
    electronics = Category(name="Electronics")
    session.add_all([v1, v2, electronics])
    await session.flush()

    phones = Category(name="Phones", parent_id=electronics.id)
    session.add(phones)
    await session.flush()

    product_a = Product(name="Phone A", brand="Acme", category_id=phones.id)
    product_b = Product(name="Phone B", brand="Bolt", category_id=phones.id)
    session.add_all([product_a, product_b])
    await session.flush()

    offers = {
        "v1_a": VendorProduct(
            vendor_id=v1.id, product_id=product_a.id, selling_price=Decimal("100.00"), quantity=5
        ),
        "v2_b": VendorProduct(
            vendor_id=v2.id, product_id=product_b.id, selling_price=Decimal("250.50"), quantity=3
        ),
        "v1_b": VendorProduct(
            vendor_id=v1.id, product_id=product_b.id, selling_price=Decimal("245.00"), quantity=1
        ),
    }
    session.add_all(offers.values())
    await session.flush()
    return {"customer": customer, "v1": v1, "v2": v2, "product_a": product_a, **offers}


async def test_defaults_come_from_the_database(db_session: AsyncSession) -> None:
    user = User(name="Ravi", email="ravi@example.com", password_hash="x")
    db_session.add(user)
    await db_session.flush()
    await db_session.refresh(user)

    assert user.id is not None
    assert user.role == UserRole.CUSTOMER
    assert user.is_active is True
    assert user.created_at is not None and user.created_at.tzinfo is not None


async def test_one_checkout_splits_into_vendor_orders(db_session: AsyncSession) -> None:
    """The doc's example: A from V1, B from V2, C from V1 -> 1 order, 2 vendor orders, 3 items."""
    data = await _catalogue(db_session)

    order = Order(
        user_id=data["customer"].id,
        total_amount=Decimal("595.50"),  # = 345.00 + 250.50 (sum of vendor subtotals)
        shipping_address="12 MG Road, Pune",
    )
    db_session.add(order)
    await db_session.flush()

    vo1 = VendorOrder(order_id=order.id, vendor_id=data["v1"].id, subtotal=Decimal("345.00"))
    vo2 = VendorOrder(order_id=order.id, vendor_id=data["v2"].id, subtotal=Decimal("250.50"))
    db_session.add_all([vo1, vo2])
    await db_session.flush()

    db_session.add_all(
        [
            OrderItem(
                vendor_order_id=vo1.id,
                vendor_product_id=data["v1_a"].id,
                quantity=1,
                unit_price=Decimal("100.00"),
                subtotal=Decimal("100.00"),
            ),
            OrderItem(
                vendor_order_id=vo1.id,
                vendor_product_id=data["v1_b"].id,
                quantity=1,
                unit_price=Decimal("245.00"),
                subtotal=Decimal("245.00"),
            ),
            OrderItem(
                vendor_order_id=vo2.id,
                vendor_product_id=data["v2_b"].id,
                quantity=1,
                unit_price=Decimal("250.50"),
                subtotal=Decimal("250.50"),
            ),
        ]
    )
    await db_session.flush()
    db_session.expunge_all()  # force a fresh load from the database below

    stmt = (
        select(Order)
        .where(Order.id == order.id)
        .options(
            selectinload(Order.vendor_orders)
            .selectinload(VendorOrder.items)
            .selectinload(OrderItem.vendor_product)
            .selectinload(VendorProduct.product)
        )
    )
    loaded = (await db_session.exec(stmt)).one()

    assert len(loaded.vendor_orders) == 2
    items_per_vendor = sorted(len(vo.items) for vo in loaded.vendor_orders)
    assert items_per_vendor == [1, 2]
    product_names = sorted(
        i.vendor_product.product.name for vo in loaded.vendor_orders for i in vo.items
    )
    assert product_names == ["Phone A", "Phone B", "Phone B"]

    # The same split expressed as a plain SQL-style join + GROUP BY.
    rows = (
        await db_session.exec(
            select(VendorOrder.vendor_id, func.count(OrderItem.id))
            .join(OrderItem, OrderItem.vendor_order_id == VendorOrder.id)
            .where(VendorOrder.order_id == order.id)
            .group_by(VendorOrder.vendor_id)
        )
    ).all()
    assert sorted(count for _, count in rows) == [1, 2]


async def test_lazy_loading_is_blocked(db_session: AsyncSession) -> None:
    data = await _catalogue(db_session)
    db_session.expunge_all()
    vendor = await db_session.get(Vendor, data["v1"].id)
    assert vendor is not None
    # lazy="raise_on_sql": touching an unloaded relationship raises instead of
    # silently running a hidden query (which would fail in async anyway).
    with pytest.raises(Exception, match="raise_on_sql"):
        _ = vendor.vendor_products


async def _assert_violates(session: AsyncSession, obj: object, constraint: str) -> None:
    session.add(obj)
    with pytest.raises(IntegrityError) as exc_info:
        await session.flush()
    assert constraint in str(exc_info.value)
    await session.rollback()  # rolls back to the savepoint; outer transaction survives


async def test_duplicate_vendor_offer_rejected(db_session: AsyncSession) -> None:
    data = await _catalogue(db_session)
    dup = VendorProduct(
        vendor_id=data["v1"].id, product_id=data["product_a"].id, selling_price=Decimal("90.00")
    )
    await _assert_violates(db_session, dup, "uq_vendor_products_vendor_id_product_id")


async def test_negative_price_rejected(db_session: AsyncSession) -> None:
    data = await _catalogue(db_session)
    bad = VendorProduct(
        vendor_id=data["v2"].id, product_id=data["product_a"].id, selling_price=Decimal("-1.00")
    )
    await _assert_violates(db_session, bad, "ck_vendor_products_selling_price_non_negative")


async def test_second_vendor_profile_for_same_user_rejected(db_session: AsyncSession) -> None:
    data = await _catalogue(db_session)
    again = Vendor(user_id=data["v1"].user_id, shop_name="Clone", business_address="X")
    await _assert_violates(db_session, again, "uq_vendors_user_id")


async def test_order_item_quantity_must_be_positive(db_session: AsyncSession) -> None:
    data = await _catalogue(db_session)
    order = Order(user_id=data["customer"].id, total_amount=Decimal("0"), shipping_address="X")
    db_session.add(order)
    await db_session.flush()
    vo = VendorOrder(order_id=order.id, vendor_id=data["v1"].id, subtotal=Decimal("0"))
    db_session.add(vo)
    await db_session.flush()
    zero = OrderItem(
        vendor_order_id=vo.id,
        vendor_product_id=data["v1_a"].id,
        quantity=0,
        unit_price=Decimal("100.00"),
        subtotal=Decimal("0"),
    )
    await _assert_violates(db_session, zero, "ck_order_items_quantity_positive")


async def test_top_level_category_names_unique(db_session: AsyncSession) -> None:
    db_session.add(Category(name="Books"))
    await db_session.flush()
    # parent_id is NULL for both: only NULLS NOT DISTINCT makes this a duplicate.
    await _assert_violates(db_session, Category(name="Books"), "uq_categories_parent_id_name")


async def test_native_enum_rejects_unknown_value(db_session: AsyncSession) -> None:
    with pytest.raises(DBAPIError, match="invalid input value for enum user_role"):
        await db_session.exec(  # type: ignore[call-overload]
            text(
                "INSERT INTO users (name, email, password_hash, role) "
                "VALUES ('Eve', 'eve@example.com', 'x', 'SUPERUSER')"
            )
        )
