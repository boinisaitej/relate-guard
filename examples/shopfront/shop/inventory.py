"""Stock reservation. NOTE: no direct tests yet."""
from shop import catalog, db


def reserve_stock(sku, qty):
    product = catalog.get_product(sku)
    if product.get("stock", 0) < qty:
        raise ValueError(f"insufficient stock for {sku}")
    product["stock"] -= qty
    db.execute("reservations", {"sku": sku, "qty": qty})
    return True


def release_stock(sku, qty):
    catalog.get_product(sku)["stock"] += qty
