import asyncio
from decimal import Decimal

from app.core.config import settings
from app.core.evaluation import (
    EVALUATION_MENU_ITEM_IDS,
    EVALUATION_LOCATION,
    EVALUATION_RESTAURANT_ID,
    EVALUATION_RIDER_ID,
    EVALUATION_SECOND_RESTAURANT_ID,
)
from app.db.models import MenuItem, Restaurant, Rider
from app.db.session import SessionLocal, engine

SEED_RESTAURANTS = (
    {
        "id": EVALUATION_RESTAURANT_ID,
        "name": "Tomato Kitchen",
        "lat": EVALUATION_LOCATION[0],
        "lng": EVALUATION_LOCATION[1],
    },
    {
        "id": EVALUATION_SECOND_RESTAURANT_ID,
        "name": "Garden Cafe",
        "lat": EVALUATION_LOCATION[0] + 0.006,
        "lng": EVALUATION_LOCATION[1] + 0.004,
    },
)
SEED_MENU = (
    {
        "id": EVALUATION_MENU_ITEM_IDS[0],
        "restaurant_id": EVALUATION_RESTAURANT_ID,
        "name": "Tomato Paneer Bowl",
        "description": "Paneer, rice, and fresh tomato chutney.",
        "price": Decimal("220.00"),
    },
    {
        "id": EVALUATION_MENU_ITEM_IDS[1],
        "restaurant_id": EVALUATION_RESTAURANT_ID,
        "name": "Masala Dosa",
        "description": "A seeded item that can be ordered and tracked.",
        "price": Decimal("160.00"),
    },
    {
        "id": EVALUATION_MENU_ITEM_IDS[2],
        "restaurant_id": EVALUATION_SECOND_RESTAURANT_ID,
        "name": "Garden Salad",
        "description": "A fresh seasonal salad.",
        "price": Decimal("140.00"),
    },
)


async def seed_evaluation_data() -> None:
    if not settings.open_evaluation:
        raise RuntimeError("Refusing to seed evaluation data unless OPEN_EVALUATION=true")

    async with SessionLocal() as db:
        for values in SEED_RESTAURANTS:
            if await db.get(Restaurant, values["id"]) is None:
                db.add(Restaurant(**values))
        if await db.get(Rider, EVALUATION_RIDER_ID) is None:
            db.add(
                Rider(
                    id=EVALUATION_RIDER_ID,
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
    async def seed_and_dispose_engine() -> None:
        try:
            await seed_evaluation_data()
        finally:
            await engine.dispose()

    asyncio.run(seed_and_dispose_engine())
