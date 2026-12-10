from decimal import Decimal

from shop.models import LineItem
from shop.pricing.discounts import apply_discount
from shop.pricing.engine import price_cart
from shop.pricing.tax import round_money


def test_round_money_half_up():
    assert round_money(Decimal("1.005")) == Decimal("1.01")


def test_discount_welcome10():
    assert apply_discount(Decimal("10.00"), "WELCOME10") == Decimal("9.00")


def test_price_cart_single_item():
    assert price_cart([LineItem("MUG", 1, Decimal("3.33"))]) == Decimal("3.60")
