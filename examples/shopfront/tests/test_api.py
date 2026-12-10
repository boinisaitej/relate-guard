from shop.api import login, products


def test_login_returns_token():
    assert login({"user_id": "u1"})["token"].startswith("u1.")


def test_products_lists_catalog():
    assert len(products({})) == 2
