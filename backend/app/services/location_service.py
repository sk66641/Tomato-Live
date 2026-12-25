import math
import json
import time
from datetime import datetime

from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Order
from app.services.surge_service import geohash_cell

EARTH_RADIUS_M = 6_371_000
ROAD_FACTOR = 1.3
PICKUP_BUFFER_SECONDS = 300
READY_ORDERS_GEO_KEY = "orders:ready:geo"
DISPATCH_QUEUE_KEY = "dispatch:queue"
DISPATCH_QUEUED_KEY = "dispatch:queued"
DISPATCH_RADIUS_KM = 20
DISPATCH_QUEUE_LEASE_SECONDS = 5
ENQUEUE_DISPATCH_ORDERS_SCRIPT = """
local now = tonumber(ARGV[1])
local expires_at = now + tonumber(ARGV[2])
local added = 0
for i = 3, #ARGV do
    local queued_until = redis.call("ZSCORE", KEYS[1], ARGV[i])
    if not queued_until or tonumber(queued_until) <= now then
        redis.call("ZADD", KEYS[1], expires_at, ARGV[i])
        redis.call("RPUSH", KEYS[2], ARGV[i])
        added = added + 1
    end
end
return added
"""


async def enqueue_dispatch_orders(redis, order_ids) -> None:
    order_ids = tuple(dict.fromkeys(str(order_id) for order_id in order_ids))
    if not order_ids:
        return
    await redis.eval(
        ENQUEUE_DISPATCH_ORDERS_SCRIPT,
        2,
        DISPATCH_QUEUED_KEY,
        DISPATCH_QUEUE_KEY,
        time.time(),
        DISPATCH_QUEUE_LEASE_SECONDS,
        *order_ids,
    )


async def enqueue_nearby_ready_orders(redis, lat: float, lng: float) -> None:
    order_ids = await redis.georadius(
        READY_ORDERS_GEO_KEY,
        lng,
        lat,
        DISPATCH_RADIUS_KM,
        unit="km",
    )
    if not order_ids:
        return
    await enqueue_dispatch_orders(redis, order_ids)


def distance_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lam = math.radians(lng2 - lng1)
    value = (
        math.sin(d_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lam / 2) ** 2
    )
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(value)))


def calculate_eta_seconds(
    lat: float,
    lng: float,
    order: Order,
    speed_mps: float = 6.0,
) -> int:
    target_lat, target_lng = (
        (order.pickup_lat, order.pickup_lng)
        if order.status in {"READY", "ACCEPTED"}
        else (order.dropoff_lat, order.dropoff_lng)
    )
    travel = distance_m(lat, lng, target_lat, target_lng) * ROAD_FACTOR
    buffer = PICKUP_BUFFER_SECONDS if order.status in {"READY", "ACCEPTED"} else 0
    return max(0, round(travel / min(max(speed_mps, 2.0), 15.0) + buffer))


async def store_location(
    redis,
    db: AsyncSession,
    rider_id: str,
    lat: float,
    lng: float,
    timestamp: datetime | None = None,
) -> None:
    previous = await redis.hgetall(f"rider:loc:{rider_id}")
    now = timestamp.timestamp() if timestamp else time.time()
    write_now = time.time()
    speed = 6.0
    if previous.get("lat") and previous.get("lng") and previous.get("updated_at"):
        elapsed = max(now - float(previous["updated_at"]), 1.0)
        observed = distance_m(
            float(previous["lat"]), float(previous["lng"]), lat, lng
        ) / elapsed
        old_speed = float(previous.get("speed_mps", 6.0))
        speed = 0.3 * min(max(observed, 0.0), 25.0) + 0.7 * old_speed
    pipe = redis.pipeline(transaction=True)
    pipe.geoadd("riders:geo", [lng, lat, rider_id])
    pipe.set(f"rider:alive:{rider_id}", "1", ex=60)
    pipe.hset(
        f"rider:loc:{rider_id}",
        mapping={
            "lat": lat,
            "lng": lng,
            "updated_at": now,
            "speed_mps": speed,
        },
    )
    cell = geohash_cell(lat, lng)
    pipe.zadd(f"surge:supply:{cell}", {rider_id: write_now})
    pipe.zremrangebyscore(f"surge:supply:{cell}", 0, write_now - 300)
    pipe.expire(f"surge:supply:{cell}", 360)
    await pipe.execute()
    await enqueue_nearby_ready_orders(redis, lat, lng)
    result = await db.execute(
        select(Order)
        .where(
            Order.rider_id == rider_id,
            Order.status.in_(("READY", "PICKED_UP")),
        )
        .order_by(
            case((Order.status == "PICKED_UP", 0), else_=1),
            Order.created_at,
        )
    )
    updates = redis.pipeline(transaction=True)
    active_orders = list(result.scalars())
    etas = [
        calculate_eta_seconds(lat, lng, order, speed) for order in active_orders
    ]
    if len(active_orders) > 1:
        first, second = active_orders[:2]
        extra_distance = 0.0
        if first.status == "READY":
            extra_distance += distance_m(
                first.pickup_lat,
                first.pickup_lng,
                first.dropoff_lat,
                first.dropoff_lng,
            )
        extra_distance += distance_m(
            first.dropoff_lat,
            first.dropoff_lng,
            second.pickup_lat,
            second.pickup_lng,
        )
        extra_distance += distance_m(
            second.pickup_lat,
            second.pickup_lng,
            second.dropoff_lat,
            second.dropoff_lng,
        )
        etas[1] = etas[0] + round(extra_distance * ROAD_FACTOR / min(max(speed, 2), 15))
    for order, eta in zip(active_orders, etas, strict=True):
        updates.set(f"order:{order.id}:eta", eta, ex=60)
        await redis.publish(
            f"order:{order.id}:track",
            json.dumps(
                {
                    "event": "location_update",
                    "rider_location": {"lat": lat, "lng": lng},
                }
            ),
        )
        await redis.publish(
            f"order:{order.id}:track",
            json.dumps({"event": "eta_update", "eta_seconds": eta}),
        )
    await updates.execute()
