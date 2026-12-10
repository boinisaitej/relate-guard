"""Retry wrapper around the card processor."""
from shop.payments import gateway

MAX_ATTEMPTS = 3


def charge_with_retry(user_id, amount):
    last = None
    for _ in range(MAX_ATTEMPTS):
        try:
            return gateway.charge(user_id, amount)
        except ConnectionError as exc:
            last = exc
    raise last
