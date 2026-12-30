"""Parcel Desk's own data: three invented shops, their rules and a few orders."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Shop:
    name: str
    site: str
    rules: dict[str, str]
    late_percent: int


SHOPS = {
    "fern-and-kettle": Shop(
        "Fern & Kettle",
        "fernandkettle.example",
        {
            "returns": "Unused items can come back within 30 days.",
            "damaged": "A damaged item is refunded at the price of that item.",
            "late": "An order that is more than 5 days late gets 10% off.",
        },
        late_percent=10,
    ),
    "northside-bikes": Shop(
        "Northside Bikes",
        "northsidebikes.example",
        {
            "returns": "Unused items can come back within 14 days.",
            "damaged": "A damaged item is refunded at the price of that item.",
            "late": "An order that is more than 5 days late gets 5% off.",
        },
        late_percent=5,
    ),
    "paperlark": Shop(
        "Paperlark",
        "paperlark.example",
        {
            "returns": "Unused items can come back within 60 days.",
            "damaged": "A damaged item is refunded at the price of that item.",
            "late": "An order that is more than 5 days late gets 10% off.",
        },
        late_percent=10,
    ),
}

ORDER = {
    "order_id": "FK-1042",
    "days_late": 8,
    "total_cents": 8400,
    "items": {"teapot": 4600, "blue cup": 1900, "green cup": 1900},
}
