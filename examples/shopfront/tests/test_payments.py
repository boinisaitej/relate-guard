from decimal import Decimal

import pytest

from shop.payments.gateway import charge
from shop.payments.retry import charge_with_retry


def test_charge_rejects_zero():
    with pytest.raises(ValueError):
        charge("u1", Decimal("0"))


def test_retry_returns_charge():
    assert charge_with_retry("u1", Decimal("5"))["ok"]
