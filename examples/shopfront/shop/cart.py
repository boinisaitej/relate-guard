"""Shopping cart state."""
from shop import catalog, db
from shop.models import LineItem


def add_item(user_id, sku, qty=1):
    price = catalog.unit_price(sku)
    return db.execute("cart", {"user_id": user_id, "item": LineItem(sku, qty, price)})


def get_cart(user_id):
    return [r["item"] for r in db.query("cart", user_id=user_id)]
