from decimal import Decimal

from shop import cart
from shop.checkout import checkout, quote


def test_order_total_rounds_tax_once():
    cart.add_item("u1", "MUG")
    cart.add_item("u1", "TEE")
    # 6.66 subtotal + 0.55 tax (8.25% rounded once on the subtotal)
    assert quote("u1") == Decimal("7.21")


def test_checkout_marks_order_paid():
    cart.add_item("u1", "MUG")
    order = checkout("u1")
    assert order.status == "paid"
