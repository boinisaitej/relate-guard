import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shop import db  # noqa: E402


@pytest.fixture(autouse=True)
def seed_db():
    db.get_conn().clear()
    db.execute("products", {"sku": "MUG", "price": "3.33", "stock": 10})
    db.execute("products", {"sku": "TEE", "price": "3.33", "stock": 10})
    yield
