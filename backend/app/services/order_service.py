import hashlib
import json
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import UserContext
from app.db.models import (
    DispatchOffer,
    IdempotencyKey,
    MenuItem,
    Order,
    OrderItem,
    OrderEvent,
    Rider,
    Restaurant,
    utcnow,
)
from app.schemas import OrderCreate
from app.services.location_service import (
    DISPATCH_QUEUED_KEY,
    READY_ORDERS_GEO_KEY,
    enqueue_dispatch_orders,
)
from app.services.surge_service import record_demand

LEGAL_TRANSITIONS = {
    "PLACED": {"ACCEPTED", "CANCELLED"},
    "ACCEPTED": {"READY", "CANCELLED"},
    "READY": {"PICKED_UP", "CANCELLED"},
    "PICKED_UP": {"DELIVERED"},
    "DELIVERED": set(),
    "CANCELLED": set(),
}


def _http_conflict(code: str, message: str) -> HTTPException:
    error = HTTPException(status_code=409, detail=message)
    error.error_code = code
    return error


async def create_order(
    db: AsyncSession,
    customer_id: str,
    key: str,
    payload: OrderCreate,
    redis=None,
) -> Order:
    normalized = json.dumps(payload.model_dump(mode="json"), sort_keys=True)
    payload_hash = hashlib.sha256(normalized.encode()).hexdigest()
    existing = await db.scalar(
        select(IdempotencyKey).where(
            IdempotencyKey.customer_id == customer_id,
            IdempotencyKey.key == key,
        )
    )
    if existing:
        if existing.payload_hash != payload_hash:
            raise _http_conflict(
                "IDEMPOTENCY_CONFLICT", "Idempotency key was used with another payload"
            )
        return await db.get(Order, existing.order_id)
    restaurant = await db.get(Restaurant, payload.restaurant_id)
    if restaurant is None or not restaurant.is_active:
        raise HTTPException(status_code=404, detail="Restaurant not found")

    if settings.app_env != "development" and (
        payload.total is not None or not payload.items
    ):
        raise HTTPException(
            status_code=422,
            detail="Production orders require menu items; total is calculated by the server",
        )

    item_rows = []
    if payload.items:
        item_ids = [item.menu_item_id for item in payload.items]
        if len(set(item_ids)) != len(item_ids):
            raise HTTPException(status_code=422, detail="Duplicate menu items are not allowed")
        menu_items = await db.scalars(
            select(MenuItem).where(
                MenuItem.id.in_(item_ids),
                MenuItem.restaurant_id == payload.restaurant_id,
                MenuItem.is_available.is_(True),
            )
        )
        menu_by_id = {item.id: item for item in menu_items}
        if len(menu_by_id) != len(item_ids):
            raise HTTPException(
                status_code=422,
                detail="One or more menu items are unavailable",
            )
        item_rows = [
            (
                menu_by_id[item.menu_item_id],
                item.quantity,
            )
            for item in payload.items
        ]
        total = sum(
            (Decimal(str(menu_item.price)) * quantity for menu_item, quantity in item_rows),
            start=Decimal("0.00"),
        )
        if total > Decimal("9999999999.99"):
            raise HTTPException(status_code=422, detail="Order total exceeds the limit")
    elif payload.total is not None:
        total = payload.total
    else:
        raise HTTPException(status_code=422, detail="Order items are required")

    order = Order(
        customer_id=customer_id,
        restaurant_id=payload.restaurant_id,
        total=total,
        is_evaluation=settings.open_evaluation,
        pickup_lat=payload.pickup_lat,
        pickup_lng=payload.pickup_lng,
        dropoff_lat=payload.dropoff_lat,
        dropoff_lng=payload.dropoff_lng,
    )
    db.add(order)
    await db.flush()
    for menu_item, quantity in item_rows:
        unit_price = Decimal(str(menu_item.price))
        line_total = unit_price * quantity
        db.add(
            OrderItem(
                order_id=order.id,
                menu_item_id=menu_item.id,
                item_name=menu_item.name,
                quantity=quantity,
                unit_price=unit_price,
                line_total=line_total,
            )
        )
    db.add(
        IdempotencyKey(
            customer_id=customer_id,
            key=key,
            payload_hash=payload_hash,
            order_id=order.id,
        )
    )
    db.add(
        OrderEvent(
            order_id=order.id,
            event_type="ORDER_PLACED",
            actor_id=customer_id,
            details={},
        )
    )
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        winner = await db.scalar(
            select(IdempotencyKey).where(
                IdempotencyKey.customer_id == customer_id,
                IdempotencyKey.key == key,
            )
        )
        if winner and winner.payload_hash == payload_hash:
            return await db.get(Order, winner.order_id)
        if winner:
            raise _http_conflict(
                "IDEMPOTENCY_CONFLICT", "Idempotency key was used with another payload"
            )
        raise
    await db.refresh(order)
    if redis is not None:
        order.surge_multiplier = await record_demand(
            redis, payload.pickup_lat, payload.pickup_lng
        )
        await db.commit()
        await db.refresh(order)
    return order


async def transition_order(
    db: AsyncSession,
    redis,
    order_id: str,
    user: UserContext,
    target: str,
) -> Order:
    order = await db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    if target not in LEGAL_TRANSITIONS.get(order.status, set()):
        raise _http_conflict("INVALID_TRANSITION", "Illegal order status transition")
    role = user["role"]
    if target == "ACCEPTED":
        if role not in {"restaurant", "admin"}:
            raise HTTPException(status_code=403, detail="Only restaurant or admin may accept")
        if role == "restaurant" and order.restaurant_id != user["id"]:
            raise HTTPException(status_code=403, detail="Restaurant identity mismatch")
        if order.payment_status != "PAID":
            raise _http_conflict("PAYMENT_REQUIRED", "Payment must be completed first")
    elif target == "READY" and role not in {"restaurant", "admin"}:
        raise HTTPException(status_code=403, detail="Only restaurant or admin may mark ready")
    elif target == "READY" and role == "restaurant" and order.restaurant_id != user["id"]:
        raise HTTPException(status_code=403, detail="Restaurant identity mismatch")
    elif target in {"PICKED_UP", "DELIVERED"}:
        if role != "rider" or order.rider_id != user["id"]:
            raise HTTPException(status_code=403, detail="Only the assigned rider may update")
    elif target == "CANCELLED":
        allowed = role == "admin" or (
            role == "customer" and order.customer_id == user["id"]
        ) or (role == "restaurant" and order.restaurant_id == user["id"])
        if not allowed:
            raise HTTPException(status_code=403, detail="Not permitted to cancel this order")
    previous = order.status
    order.status = target
    order.updated_at = utcnow()
    rider_to_unassign = None
    if target == "DELIVERED" and order.rider_id:
        rider = await db.scalar(
            select(Rider).where(Rider.id == order.rider_id).with_for_update()
        )
        if rider:
            rider.active_order_count -= 1
        rider_to_unassign = order.rider_id
    if target == "CANCELLED":
        offers = await db.scalars(
            select(DispatchOffer)
            .where(DispatchOffer.order_id == order.id, DispatchOffer.status == "PENDING")
            .with_for_update()
        )
        for offer in offers:
            offer.status = "CANCELLED"
        if order.rider_id:
            rider = await db.scalar(
                select(Rider).where(Rider.id == order.rider_id).with_for_update()
            )
            if rider:
                rider.active_order_count -= 1
            rider_to_unassign = order.rider_id
    db.add(
        OrderEvent(
            order_id=order.id,
            event_type="STATUS_CHANGED",
            actor_id=user["id"],
            details={"from": previous, "to": target},
        )
    )
    await db.commit()
    if rider_to_unassign:
        await redis.srem(f"rider:orders:{rider_to_unassign}", order.id)
    if target == "CANCELLED":
        await redis.zrem(READY_ORDERS_GEO_KEY, order.id)
        await redis.zrem(DISPATCH_QUEUED_KEY, order.id)
    if target == "READY":
        pipe = redis.pipeline(transaction=True)
        pipe.geoadd(
            READY_ORDERS_GEO_KEY,
            [order.pickup_lng, order.pickup_lat, order.id],
        )
        await pipe.execute()
        await enqueue_dispatch_orders(redis, [order.id])
    await redis.publish(
        f"order:{order.id}:track",
        json.dumps({"event": "status_update", "status": target}),
    )
    await db.refresh(order)
    return order
