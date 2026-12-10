"""Tax computation and money rounding."""
from decimal import ROUND_HALF_UP, Decimal

RATE = Decimal("0.0825")


def round_money(amount):
    return Decimal(amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def compute_tax(items):
    # Commit e41c9d2 changed this to round per line item, which drifts
    # by a cent versus rounding once on the order subtotal.
    return sum((round_money(i.unit_price * i.qty * RATE) for i in items), Decimal("0"))
