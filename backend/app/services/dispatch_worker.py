import asyncio
import logging
from datetime import timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.db.models import DispatchOffer, Order, OrderEvent, Rider, utcnow
from app.services.location_service import (
    DISPATCH_QUEUE_KEY,
    DISPATCH_QUEUED_KEY,
    READY_ORDERS_GEO_KEY,
    distance_m,
    enqueue_dispatch_orders,
)

RADII_KM = (3, 6, 15)
OFFER_SECONDS = 30
DISPATCH_RECOVERY_SECONDS = 15
logger = logging.getLogger(__name__)


async def dispatch_order(db_factory, redis, order_id: str) -> None:
    async with db_factory() as db:
        order = await db.scalar(
            select(Order)
            .where(Order.id == order_id)
            .with_for_update(skip_locked=True)
        )
        if order is None or order.status != "READY" or order.rider_id is not None:
            await redis.zrem(READY_ORDERS_GEO_KEY, order_id)
            await redis.zrem(DISPATCH_QUEUED_KEY, order_id)
            return
        pending_offer = await db.scalar(
            select(DispatchOffer.id)
            .where(
                DispatchOffer.order_id == order_id,
                DispatchOffer.status == "PENDING",
                DispatchOffer.expires_at > utcnow(),
            )
            .limit(1)
        )
        if pending_offer is not None:
            await redis.zadd(
                DISPATCH_QUEUED_KEY,
                {order_id: utcnow().timestamp() + OFFER_SECONDS},
            )
            return
        attempted = set(
            (
                await db.scalars(
                    select(DispatchOffer.rider_id).where(
                        DispatchOffer.order_id == order_id,
                        DispatchOffer.status.in_(("PENDING", "EXPIRED", "DECLINED")),
                    )
                )
            ).all()
        )
        found: list[tuple[float, Rider]] = []
        for base_radius in RADII_KM:
            radius = min(base_radius * max(order.surge_multiplier, 1.0), 20)
            nearby = await redis.georadius(
                "riders:geo",
                order.pickup_lng,
                order.pickup_lat,
                radius,
                unit="km",
                withdist=True,
                sort="ASC",
            )
            ids = [str(item[0]) for item in nearby if str(item[0]) not in attempted]
            alive_ids = [
                rider_id
                for rider_id in ids
                if await redis.exists(f"rider:alive:{rider_id}")
            ]
            if not alive_ids:
                continue
            riders = await db.scalars(
                select(Rider).where(
                    Rider.id.in_(alive_ids),
                    Rider.is_active.is_(True),
                    Rider.active_order_count < Rider.capacity,
                )
            )
            positions = {str(item[0]): float(item[1]) * 1000 for item in nearby}
            for rider in riders:
                if rider.active_order_count == 0:
                    found.append((positions[rider.id], rider))
                    continue
                if rider.capacity < 2:
                    continue
                assigned = await db.scalar(
                    select(Order).where(
                        Order.rider_id == rider.id,
                        Order.status.in_(("READY", "PICKED_UP")),
                    )
                )
                location = await redis.hgetall(f"rider:loc:{rider.id}")
                if assigned is None or not location:
                    continue
                pickup_distance = distance_m(
                    float(location["lat"]),
                    float(location["lng"]),
                    order.pickup_lat,
                    order.pickup_lng,
                )
                direct_to_existing = distance_m(
                    float(location["lat"]),
                    float(location["lng"]),
                    assigned.dropoff_lat,
                    assigned.dropoff_lng,
                )
                detour = (
                    pickup_distance
                    + distance_m(
                        order.pickup_lat,
                        order.pickup_lng,
                        order.dropoff_lat,
                        order.dropoff_lng,
                    )
                    + distance_m(
                        order.dropoff_lat,
                        order.dropoff_lng,
                        assigned.dropoff_lat,
                        assigned.dropoff_lng,
                    )
                    - direct_to_existing
                )
                if pickup_distance <= 500 and detour < 1500:
                    found.append((positions[rider.id], rider))
            if found:
                break
        if not found:
            order.delay_reason = "NO_RIDER_AVAILABLE"
            db.add(
                OrderEvent(
                    order_id=order.id,
                    event_type="DISPATCH_ATTEMPT",
                    details={"result": "NO_RIDER_AVAILABLE"},
                )
            )
            await db.commit()
            return
        prioritize_batches = order.surge_multiplier > 1.0
        _, rider = min(
            found,
            key=lambda item: (
                0
                if prioritize_batches and item[1].active_order_count == 1
                else 1,
                item[0],
            ),
        )
        offer = DispatchOffer(
            order_id=order.id,
            rider_id=rider.id,
            status="PENDING",
            expires_at=utcnow() + timedelta(seconds=OFFER_SECONDS),
        )
        db.add(offer)
        await db.flush()
        db.add(
            OrderEvent(
                order_id=order.id,
                event_type="DISPATCH_OFFERED",
                details={"offer_id": offer.id, "rider_id": rider.id},
            )
        )
        await db.commit()
        await redis.zadd(
            DISPATCH_QUEUED_KEY,
            {order.id: offer.expires_at.timestamp()},
        )
        await redis.publish(
            f"rider:{rider.id}:offers",
            f'{{"offer_id":"{offer.id}","order_id":"{order.id}"}}',
        )


async def accept_offer(db_factory, redis, rider_id: str, offer_id: str) -> dict:
    async with db_factory() as db:
        offer_hint = await db.get(DispatchOffer, offer_id)
        if offer_hint is None or offer_hint.rider_id != rider_id:
            from fastapi import HTTPException

            raise HTTPException(status_code=404, detail="Offer not found")
        # All competing acceptors acquire rows in this fixed order.
        order = await db.scalar(
            select(Order).where(Order.id == offer_hint.order_id).with_for_update()
        )
        rider = await db.scalar(
            select(Rider).where(Rider.id == rider_id).with_for_update()
        )
        offer = await db.scalar(
            select(DispatchOffer)
            .where(DispatchOffer.id == offer_id)
            .with_for_update()
        )
        from fastapi import HTTPException

        if order is None or rider is None or offer is None:
            raise HTTPException(status_code=404, detail="Offer not found")
        if not rider.is_active:
            raise HTTPException(status_code=403, detail="Delivery partner is disabled")
        now = utcnow()
        expiry = offer.expires_at
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        if offer.status != "PENDING" or expiry <= now:
            if offer.status == "PENDING":
                offer.status = "EXPIRED"
                db.add(
                    OrderEvent(
                        order_id=order.id,
                        event_type="OFFER_EXPIRED",
                        details={"offer_id": offer.id, "rider_id": rider.id},
                    )
                )
            requeue = order.rider_id is None and order.status == "READY"
            await db.commit()
            if requeue:
                await redis.zrem(DISPATCH_QUEUED_KEY, order.id)
                await enqueue_dispatch_orders(redis, [order.id])
            error = HTTPException(status_code=409, detail="Offer has expired")
            error.error_code = "OFFER_EXPIRED"
            raise error
        if order.rider_id is not None or order.status != "READY":
            error = HTTPException(status_code=409, detail="Order is already assigned")
            error.error_code = "ORDER_ALREADY_ASSIGNED"
            raise error
        if rider.active_order_count >= rider.capacity:
            error = HTTPException(status_code=409, detail="Rider is at capacity")
            error.error_code = "RIDER_AT_CAPACITY"
            raise error
        offer.status = "ACCEPTED"
        order.rider_id = rider.id
        rider.active_order_count += 1
        competing = await db.scalars(
            select(DispatchOffer)
            .where(
                DispatchOffer.order_id == order.id,
                DispatchOffer.id != offer.id,
                DispatchOffer.status == "PENDING",
            )
            .with_for_update()
        )
        for other in competing:
            other.status = "SUPERSEDED"
        db.add(
            OrderEvent(
                order_id=order.id,
                event_type="RIDER_ASSIGNED",
                actor_id=rider.id,
                details={"offer_id": offer.id},
            )
        )
        await db.commit()
    await redis.zrem(READY_ORDERS_GEO_KEY, order.id)
    await redis.zrem(DISPATCH_QUEUED_KEY, order.id)
    await redis.sadd(f"rider:orders:{rider_id}", order.id)
    await redis.publish(
        f"order:{order.id}:track",
        f'{{"event":"status_update","status":"READY","rider_id":"{rider_id}"}}',
    )
    return {"offer_id": offer_id, "order_id": order.id}


async def expire_offers(db_factory, redis) -> None:
    async with db_factory() as db:
        now = utcnow()
        expired = await db.scalars(
            select(DispatchOffer)
            .where(
                DispatchOffer.status == "PENDING",
                DispatchOffer.expires_at <= now,
            )
            .with_for_update(skip_locked=True)
        )
        order_ids = set()
        for offer in expired:
            offer.status = "EXPIRED"
            order_ids.add(offer.order_id)
            db.add(
                OrderEvent(
                    order_id=offer.order_id,
                    event_type="OFFER_EXPIRED",
                    details={"offer_id": offer.id, "rider_id": offer.rider_id},
                )
            )
        await db.commit()
        for order_id in order_ids:
            order = await db.get(Order, order_id)
            if order and order.status == "READY" and order.rider_id is None:
                await redis.zrem(DISPATCH_QUEUED_KEY, order_id)
                await enqueue_dispatch_orders(redis, [order_id])


async def recover_dispatch_queue(db_factory, redis, *, force: bool = False) -> None:
    async with db_factory() as db:
        now = utcnow()
        active_result = await db.scalars(
            select(DispatchOffer.order_id).where(
                DispatchOffer.status == "PENDING",
                DispatchOffer.expires_at > now,
            )
        )
        active_orders = set(active_result.all())
        recent_attempts = set()
        if not force:
            recent_result = await db.scalars(
                select(OrderEvent.order_id).where(
                    OrderEvent.event_type == "DISPATCH_ATTEMPT",
                    OrderEvent.created_at
                    >= now - timedelta(seconds=DISPATCH_RECOVERY_SECONDS),
                )
            )
            recent_attempts = set(recent_result.all())
        ready_orders = (
            await db.execute(
                select(Order.id, Order.pickup_lng, Order.pickup_lat).where(
                    Order.status == "READY",
                    Order.rider_id.is_(None),
                )
            )
        ).all()
        if not ready_orders:
            return
        pipe = redis.pipeline(transaction=True)
        geo_members = []
        orders_to_enqueue = []
        for order_id, pickup_lng, pickup_lat in ready_orders:
            geo_members.extend((pickup_lng, pickup_lat, order_id))
            if order_id not in active_orders and order_id not in recent_attempts:
                orders_to_enqueue.append(order_id)
        pipe.geoadd(READY_ORDERS_GEO_KEY, geo_members)
        await pipe.execute()
        await enqueue_dispatch_orders(redis, orders_to_enqueue)


async def worker_loop(db_factory, redis) -> None:
    while True:
        try:
            await recover_dispatch_queue(db_factory, redis, force=True)
            break
        except (SQLAlchemyError, OSError):
            logger.exception(
                "Dispatch worker database check failed; retrying in 5 seconds"
            )
            await asyncio.sleep(5)

    async def expiry_loop():
        while True:
            await expire_offers(db_factory, redis)
            await asyncio.sleep(1)

    async def offline_loop():
        while True:
            riders = await redis.zrange("riders:geo", 0, -1)
            for rider_id in riders:
                if not await redis.exists(f"rider:alive:{rider_id}"):
                    await redis.zrem("riders:geo", rider_id)
            await asyncio.sleep(15)

    async def queue_loop():
        while True:
            item = await redis.blpop(DISPATCH_QUEUE_KEY, timeout=5)
            if item:
                await dispatch_order(db_factory, redis, item[1])

    async def recovery_loop():
        while True:
            await asyncio.sleep(DISPATCH_RECOVERY_SECONDS)
            await recover_dispatch_queue(db_factory, redis)

    await asyncio.gather(
        expiry_loop(), offline_loop(), queue_loop(), recovery_loop()
    )


async def batched_candidate_is_eligible(
    redis, rider_id: str, pickup: tuple[float, float], dropoff: tuple[float, float]
) -> bool:
    location = await redis.hgetall(f"rider:loc:{rider_id}")
    if not location:
        return False
    lat, lng = float(location["lat"]), float(location["lng"])
    return (
        distance_m(lat, lng, pickup[0], pickup[1]) <= 500
        and distance_m(pickup[0], pickup[1], dropoff[0], dropoff[1]) < 1500
    )
