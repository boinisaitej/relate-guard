"""Orchestrates pricing, stock, payment and receipts."""
from shop import cart, inventory, notifications
from shop.models import Order
from shop.payments.retry import charge_with_retry
from shop.pricing.engine import price_cart


def checkout(user_id, code=None):
    items = cart.get_cart(user_id)
    order = Order(user_id, items)
    order.total = price_cart(items, code)
    for i in items:
        inventory.reserve_stock(i.sku, i.qty)
    charge_with_retry(user_id, order.total)
    order.status = "paid"
    notifications.send_receipt(order)
    return order


def quote(user_id, code=None):
    return price_cart(cart.get_cart(user_id), code)
