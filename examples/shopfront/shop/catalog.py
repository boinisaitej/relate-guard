"""Product catalog lookups."""
from decimal import Decimal

from shop import db


def get_product(sku):
    rows = db.query("products", sku=sku)
    if not rows:
        raise KeyError(sku)
    return rows[0]


def list_products():
    return db.query("products")


def unit_price(sku):
    return Decimal(str(get_product(sku)["price"]))
