import json

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import UserContext, require_roles
from app.db.models import Order, OrderEvent
from app.db.session import get_db
from app.schemas import RazorpayOrderRequest
from app.services.payment_service import (
    create_razorpay_order,
    process_razorpay_webhook,
    process_webhook,
    verify_razorpay_signature,
    verify_signature,
)

router = APIRouter(prefix="/api/payments", tags=["payments"])


@router.post("/webhook")
async def payment_webhook(
    request: Request,
    signature: str | None = Header(default=None, alias="X-Signature"),
    razorpay_signature: str | None = Header(
        default=None, alias="X-Razorpay-Signature"
    ),
    razorpay_event_id: str | None = Header(
        default=None, alias="X-Razorpay-Event-Id"
    ),
    db: AsyncSession = Depends(get_db),
):
    if settings.demo_mode:
        raise HTTPException(
            status_code=404, detail="External payment webhooks are disabled in demo mode"
        )
    raw_body = await request.body()
    if razorpay_signature:
        if not razorpay_event_id or len(razorpay_event_id) > 255:
            raise HTTPException(status_code=422, detail="Invalid Razorpay event ID")
        verify_razorpay_signature(raw_body, razorpay_signature)
    elif settings.app_env != "development":
        raise HTTPException(status_code=401, detail="Razorpay signature is required")
    else:
        verify_signature(raw_body, signature)

    try:
        body = json.loads(raw_body)
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON body") from exc

    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="Invalid webhook payload")

    if razorpay_signature:
        applied = await process_razorpay_webhook(db, razorpay_event_id, body)
        return {"received": True, "applied": applied}

    if not isinstance(body.get("id"), str):
        raise HTTPException(status_code=422, detail="Invalid webhook payload")
    applied = await process_webhook(db, body)
    return {"received": True, "applied": applied}


@router.post("/orders")
async def create_payment_order(
    payload: RazorpayOrderRequest,
    user: UserContext = Depends(require_roles("customer")),
    db: AsyncSession = Depends(get_db),
):
    order = await db.scalar(
        select(Order).where(Order.id == payload.order_id).with_for_update()
    )
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.customer_id != user["id"]:
        raise HTTPException(status_code=403, detail="Not permitted to pay for this order")
    if order.status != "PLACED" or order.payment_status != "PENDING":
        raise HTTPException(status_code=409, detail="Order is not awaiting payment")

    if settings.demo_mode:
        order.razorpay_order_id = order.razorpay_order_id or f"demo_{order.id}"
        await db.commit()
        return {
            "key_id": "demo",
            "order_id": order.razorpay_order_id,
            "amount": int(order.total * 100),
            "currency": "INR",
            "demo_mode": True,
        }

    if order.razorpay_order_id is None:
        provider_order = await create_razorpay_order(order)
        order.razorpay_order_id = provider_order["id"]
        await db.commit()
    else:
        await db.commit()

    return {
        "key_id": settings.razorpay_key_id,
        "order_id": order.razorpay_order_id,
        "amount": int(order.total * 100),
        "currency": "INR",
    }


@router.post("/demo/complete")
async def complete_demo_payment(
    payload: RazorpayOrderRequest,
    user: UserContext = Depends(require_roles("customer")),
    db: AsyncSession = Depends(get_db),
):
    if not settings.demo_mode:
        raise HTTPException(status_code=404, detail="Demo payments are disabled")
    order = await db.scalar(
        select(Order).where(Order.id == payload.order_id).with_for_update()
    )
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.customer_id != user["id"] or not order.is_demo:
        raise HTTPException(status_code=403, detail="Not permitted to pay for this order")
    if order.payment_status == "PAID" and order.razorpay_order_id == f"demo_{order.id}":
        return {"paid": True, "demo_mode": True}
    if (
        order.status != "PLACED"
        or order.payment_status != "PENDING"
        or order.razorpay_order_id != f"demo_{order.id}"
    ):
        raise HTTPException(status_code=409, detail="Order is not awaiting demo payment")
    order.payment_status = "PAID"
    order.razorpay_payment_id = f"demo_payment_{order.id}"
    db.add(
        OrderEvent(
            order_id=order.id,
            event_type="DEMO_PAYMENT_SUCCEEDED",
            details={"demo_mode": True},
        )
    )
    await db.commit()
    return {"paid": True, "demo_mode": True}
