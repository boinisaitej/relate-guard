"""Promotion codes."""
from decimal import Decimal

from shop.pricing.tax import round_money

CODES = {"WELCOME10": Decimal("0.10"), "VIP20": Decimal("0.20")}


def apply_discount(subtotal, code):
    rate = CODES.get(code, Decimal("0"))
    return round_money(subtotal * (1 - rate))
