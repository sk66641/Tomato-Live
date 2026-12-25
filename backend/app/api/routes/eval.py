from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import create_access_token
from app.db.models import Restaurant, Rider
from app.db.session import get_db
from app.schemas import ActorsRequest

router = APIRouter(prefix="/api/eval", tags=["evaluation"])


@router.post("/actors")
async def create_actors(
    payload: ActorsRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    if not settings.enable_eval_hooks:
        raise HTTPException(status_code=404, detail="Not found")
    lat, lng = payload.near.get("lat"), payload.near.get("lng")
    if lat is None or lng is None or not -90 <= lat <= 90 or not -180 <= lng <= 180:
        raise HTTPException(status_code=422, detail="near must contain valid lat/lng")
    riders, restaurants, customers = [], [], []
    for _ in range(payload.riders):
        rider = Rider(capacity=payload.rider_capacity, active_order_count=0)
        db.add(rider)
        await db.flush()
        rider_lat, rider_lng = lat + (uuid4().int % 1000) / 100000, lng
        pipe = request.app.state.redis.pipeline(transaction=True)
        pipe.geoadd("riders:geo", [rider_lng, rider_lat, rider.id])
        pipe.set(f"rider:alive:{rider.id}", "1", ex=60)
        pipe.hset(
            f"rider:loc:{rider.id}", mapping={"lat": rider_lat, "lng": rider_lng}
        )
        await pipe.execute()
        riders.append(
            {
                "id": rider.id,
                "token": create_access_token(rider.id, "rider"),
                "capacity": rider.capacity,
            }
        )
    for index in range(payload.restaurants):
        restaurant = Restaurant(
            name=f"Evaluation Restaurant {index + 1}", lat=lat, lng=lng
        )
        db.add(restaurant)
        await db.flush()
        restaurants.append(
            {
                "id": restaurant.id,
                "token": create_access_token(restaurant.id, "restaurant"),
            }
        )
    for _ in range(payload.customers):
        customer_id = str(uuid4())
        customers.append(
            {
                "id": customer_id,
                "token": create_access_token(customer_id, "customer"),
            }
        )
    await db.commit()
    return {"riders": riders, "restaurants": restaurants, "customers": customers}
