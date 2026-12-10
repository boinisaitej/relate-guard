"""Plain data objects."""
from dataclasses import dataclass, field
from decimal import Decimal


@dataclass
class LineItem:
    sku: str
    qty: int
    unit_price: Decimal


@dataclass
class Order:
    user_id: str
    items: list = field(default_factory=list)
    total: Decimal = Decimal("0")
    status: str = "new"
