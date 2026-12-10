"""HTTP handlers."""
from shop import cart, catalog, checkout
from shop.auth import session
from shop.payments import gateway
from shop.routing import route


@route("POST /login")
def login(body):
    return {"token": session.create_session(body["user_id"])}


@route("GET /products")
def products(body):
    return catalog.list_products()


@route("POST /cart/items")
def add_to_cart(body):
    user = session.validate_session(body["token"])
    return cart.add_item(user, body["sku"], body.get("qty", 1))


@route("GET /checkout/quote")
def checkout_quote(body):
    user = session.validate_session(body["token"])
    return {"total": str(checkout.quote(user, body.get("code")))}


@route("POST /checkout")
def place_order(body):
    user = session.validate_session(body["token"])
    return checkout.checkout(user, body.get("code"))


@route("POST /refunds")
def refund(body):
    session.validate_session(body["token"])
    return gateway.refund(body["charge_id"])
