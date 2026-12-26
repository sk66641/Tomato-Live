import json

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import (
    UserContext,
    current_user,
    optional_current_user,
    require_roles,
)
from app.db.models import Order
from app.db.session import get_db
from app.schemas import OrderCreate, OrderOut, StatusUpdate
from app.services.order_service import create_order, transition_order
from app.services.tracking_service import tracking_events

router = APIRouter(prefix="/api/orders", tags=["orders"])


@router.get("", response_model=list[OrderOut])
async def list_orders(
    user: UserContext = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    query = select(Order)
    if user["role"] == "customer":
        query = query.where(Order.customer_id == user["id"])
    elif user["role"] == "restaurant":
        query = query.where(Order.restaurant_id == user["id"])
    elif user["role"] == "rider":
        query = query.where(Order.rider_id == user["id"])
    elif user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    orders = await db.scalars(query.order_by(Order.created_at.desc()).limit(100))
    return list(orders)


@router.post("", response_model=OrderOut, status_code=201)
async def post_order(
    payload: OrderCreate,
    request: Request,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=1),
    user: UserContext = Depends(require_roles("customer")),
    db: AsyncSession = Depends(get_db),
):
    return await create_order(
        db, user["id"], idempotency_key, payload, request.app.state.redis
    )


@router.post("/{order_id}/status", response_model=OrderOut)
async def post_status(
    order_id: str,
    payload: StatusUpdate,
    request: Request,
    user: UserContext = Depends(
        require_roles("restaurant", "rider", "customer", "admin")
    ),
    db: AsyncSession = Depends(get_db),
):
    return await transition_order(
        db, request.app.state.redis, order_id, user, payload.status
    )


@router.get("/{order_id}")
async def get_order(
    order_id: str,
    request: Request,
    user: UserContext = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    order = await db.get(Order, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    permitted = user["role"] == "admin" or (
        user["role"] == "customer" and order.customer_id == user["id"]
    ) or (user["role"] == "rider" and order.rider_id == user["id"]) or (
        user["role"] == "restaurant" and order.restaurant_id == user["id"]
    )
    if not permitted:
        raise HTTPException(status_code=403, detail="Not permitted to view this order")
    location = None
    if order.rider_id and await request.app.state.redis.exists(
        f"rider:alive:{order.rider_id}"
    ):
        location = await request.app.state.redis.hgetall(
            f"rider:loc:{order.rider_id}"
        ) or None
    response = OrderOut.model_validate(order).model_dump(mode="json")
    response["rider_location"] = location
    live_eta = await request.app.state.redis.get(f"order:{order.id}:eta")
    if live_eta is not None:
        response["eta_seconds"] = int(live_eta)
    return response


@router.get("/{order_id}/track")
async def track_order(
    order_id: str,
    request: Request,
    token: str | None = None,
    workspace: str | None = None,
    user: UserContext | None = Depends(optional_current_user),
    db: AsyncSession = Depends(get_db),
):
    if user is None:
        from app.core.security import decode_access_token_async

        user = await decode_access_token_async(token, workspace)
    order = await db.get(Order, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    if not (
        user["role"] == "admin"
        or (user["role"] == "customer" and order.customer_id == user["id"])
        or (user["role"] == "rider" and order.rider_id == user["id"])
        or (user["role"] == "restaurant" and order.restaurant_id == user["id"])
    ):
        raise HTTPException(status_code=403, detail="Not permitted to track this order")
    location = None
    if order.rider_id and await request.app.state.redis.exists(
        f"rider:alive:{order.rider_id}"
    ):
        location = await request.app.state.redis.hgetall(f"rider:loc:{order.rider_id}")
    live_eta = await request.app.state.redis.get(f"order:{order.id}:eta")
    snapshot = {
        "status": order.status,
        "rider_location": location or None,
        "eta_seconds": int(live_eta) if live_eta is not None else order.eta_seconds,
    }
    return StreamingResponse(
        tracking_events(request.app.state.redis, order.id, snapshot),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
