import asyncio
from decimal import Decimal

from app.core.config import settings
from app.core.demo import (
    DEMO_MENU_ITEM_IDS,
    DEMO_LOCATION,
    DEMO_RESTAURANT_ID,
    DEMO_RIDER_ID,
    DEMO_SECOND_RESTAURANT_ID,
)
from app.db.models import MenuItem, Restaurant, Rider
from app.db.session import SessionLocal

SEED_RESTAURANTS = (
    {
        "id": DEMO_RESTAURANT_ID,
        "name": "Demo Tomato Kitchen",
        "lat": DEMO_LOCATION[0],
        "lng": DEMO_LOCATION[1],
    },
    {
        "id": DEMO_SECOND_RESTAURANT_ID,
        "name": "Demo Garden Cafe",
        "lat": DEMO_LOCATION[0] + 0.006,
        "lng": DEMO_LOCATION[1] + 0.004,
    },
)
SEED_MENU = (
    {
        "id": DEMO_MENU_ITEM_IDS[0],
        "restaurant_id": DEMO_RESTAURANT_ID,
        "name": "Demo Tomato Paneer Bowl",
        "description": "A demo menu item for the complete order flow.",
        "price": Decimal("220.00"),
    },
    {
        "id": DEMO_MENU_ITEM_IDS[1],
        "restaurant_id": DEMO_RESTAURANT_ID,
        "name": "Demo Masala Dosa",
        "description": "A seeded item that can be ordered and tracked.",
        "price": Decimal("160.00"),
    },
    {
        "id": DEMO_MENU_ITEM_IDS[2],
        "restaurant_id": DEMO_SECOND_RESTAURANT_ID,
        "name": "Demo Garden Salad",
        "description": "A second restaurant's demo menu item.",
        "price": Decimal("140.00"),
    },
)


async def seed_demo_data() -> None:
    if not settings.demo_mode:
        raise RuntimeError("Refusing to seed demo data unless DEMO_MODE=true")

    async with SessionLocal() as db:
        for values in SEED_RESTAURANTS:
            if await db.get(Restaurant, values["id"]) is None:
                db.add(Restaurant(**values))
        if await db.get(Rider, DEMO_RIDER_ID) is None:
            db.add(
                Rider(
                    id=DEMO_RIDER_ID,
                    capacity=2,
                    active_order_count=0,
                )
            )
        for values in SEED_MENU:
            item = await db.get(MenuItem, values["id"])
            if item is None:
                db.add(MenuItem(**values))
        await db.commit()


if __name__ == "__main__":
    asyncio.run(seed_demo_data())
