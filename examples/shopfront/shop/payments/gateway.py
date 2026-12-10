"""Card processor client."""
from shop import db


def charge(user_id, amount):
    if amount <= 0:
        raise ValueError("amount must be positive")
    return db.execute("charges", {"user_id": user_id, "amount": amount, "ok": True})


def refund(charge_id):
    return db.execute("refunds", {"charge_id": charge_id})
