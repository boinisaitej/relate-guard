"""Turns a cart into a priced order total."""
from decimal import Decimal

from shop import catalog
from shop.pricing import discounts, tax


def subtotal(items):
    return sum((i.unit_price * i.qty for i in items), Decimal("0"))


def price_cart(items, code=None):
    for i in items:
        catalog.get_product(i.sku)
    base = discounts.apply_discount(subtotal(items), code) if code else subtotal(items)
    return tax.round_money(base + tax.compute_tax(items))
