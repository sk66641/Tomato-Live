import hashlib
import hmac
import logging
import time
from decimal import Decimal, InvalidOperation

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

import httpx

from app.core.config import settings
from app.db.models import Order, OrderEvent, WebhookEvent

logger = logging.getLogger(__name__)


def verify_signature(raw_body: bytes, signature: str | None, now: int | None = None) -> None:
    if not signature:
        raise HTTPException(status_code=401, detail="Missing webhook signature")
    values = {}
    for part in signature.split(","):
        key, separator, value = part.partition("=")
        if separator:
            values[key.strip()] = value.strip()
    try:
        timestamp = int(values["t"])
        supplied = values["v1"]
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=401, detail="Invalid webhook signature") from exc
    current = int(time.time()) if now is None else now
    if abs(current - timestamp) > 300:
        raise HTTPException(status_code=401, detail="Stale webhook signature")
    signed = str(timestamp).encode() + b"." + raw_body
    expected = hmac.new(
        settings.webhook_secret.encode(), signed, hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected, supplied):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")


def verify_razorpay_signature(raw_body: bytes, signature: str | None) -> None:
    if not signature:
        raise HTTPException(status_code=401, detail="Missing webhook signature")
    secret = settings.razorpay_webhook_secret
    if not secret:
        raise HTTPException(status_code=503, detail="Payment webhook is not configured")
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")


async def create_razorpay_order(order: Order) -> dict:
    if not settings.razorpay_key_id or not settings.razorpay_key_secret:
        raise HTTPException(status_code=503, detail="Payment provider is not configured")
    amount = int(order.total * 100)
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                "https://api.razorpay.com/v1/orders",
                auth=(settings.razorpay_key_id, settings.razorpay_key_secret),
                json={
                    "amount": amount,
                    "currency": "INR",
                    "receipt": order.id,
                    "notes": {"tomato_order_id": order.id},
                },
            )
            response.raise_for_status()
            provider_order = response.json()
    except httpx.HTTPError as exc:
        logger.exception("Razorpay order creation failed")
        raise HTTPException(
            status_code=502, detail="Payment provider order creation failed"
        ) from exc
    except ValueError as exc:
        logger.exception("Razorpay returned invalid JSON when creating an order")
        raise HTTPException(
            status_code=502, detail="Payment provider returned an invalid response"
        ) from exc

    if (
        not isinstance(provider_order, dict)
        or not isinstance(provider_order.get("id"), str)
        or provider_order.get("amount") != amount
        or provider_order.get("currency") != "INR"
    ):
        raise HTTPException(
            status_code=502, detail="Payment provider returned an invalid order"
        )
    return provider_order


async def process_webhook(db: AsyncSession, body: dict) -> bool:
    event_id = body["id"]
    existing = await db.scalar(
        select(WebhookEvent).where(WebhookEvent.event_id == event_id)
    )
    if existing:
        return False
    if body.get("type") == "payment.succeeded":
        data = body.get("data")
        if not isinstance(data, dict) or not isinstance(data.get("order_id"), str):
            raise HTTPException(status_code=422, detail="Invalid payment data")
        amount = data.get("amount")
        if isinstance(amount, bool) or not isinstance(amount, (int, float)):
            raise HTTPException(status_code=422, detail="Invalid payment amount")
        try:
            received_amount = Decimal(str(amount))
        except InvalidOperation as exc:
            raise HTTPException(status_code=422, detail="Invalid payment amount") from exc
        order = await db.scalar(
            select(Order).where(Order.id == data["order_id"]).with_for_update()
        )
        if order is None:
            raise HTTPException(status_code=404, detail="Order not found")
        expected_amount = Decimal(str(order.total))
        if (
            not received_amount.is_finite()
            or not expected_amount.is_finite()
            or received_amount != expected_amount
        ):
            error = HTTPException(
                status_code=409, detail="Payment amount does not match order total"
            )
            error.error_code = "PAYMENT_AMOUNT_MISMATCH"
            raise error
        db.add(WebhookEvent(event_id=event_id))
        order.payment_status = "PAID"
        db.add(
            OrderEvent(
                order_id=order.id,
                event_type="PAYMENT_SUCCEEDED",
                details={"event_id": event_id},
            )
        )
    else:
        db.add(WebhookEvent(event_id=event_id))
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return False
    return True


async def process_razorpay_webhook(
    db: AsyncSession, event_id: str, body: dict
) -> bool:
    existing = await db.scalar(
        select(WebhookEvent).where(WebhookEvent.event_id == event_id)
    )
    if existing:
        return False

    event_type = body.get("event")
    payment = None
    if event_type in {"payment.captured", "order.paid"}:
        payload = body.get("payload")
        payment_data = payload.get("payment") if isinstance(payload, dict) else None
        payment = payment_data.get("entity") if isinstance(payment_data, dict) else None
        if not isinstance(payment, dict):
            raise HTTPException(status_code=422, detail="Invalid Razorpay payment payload")

    applied = False
    if payment is not None:
        provider_order_id = payment.get("order_id")
        payment_id = payment.get("id")
        amount = payment.get("amount")
        currency = payment.get("currency")
        if (
            not isinstance(provider_order_id, str)
            or not isinstance(payment_id, str)
            or isinstance(amount, bool)
            or not isinstance(amount, int)
            or currency != "INR"
            or payment.get("status") != "captured"
        ):
            raise HTTPException(status_code=422, detail="Invalid Razorpay payment data")

        order = await db.scalar(
            select(Order)
            .where(Order.razorpay_order_id == provider_order_id)
            .with_for_update()
        )
        if order is None:
            raise HTTPException(status_code=404, detail="Order not found")
        if amount != int(order.total * 100):
            error = HTTPException(
                status_code=409, detail="Payment amount does not match order total"
            )
            error.error_code = "PAYMENT_AMOUNT_MISMATCH"
            raise error
        if order.payment_status != "PAID":
            order.payment_status = "PAID"
            order.razorpay_payment_id = payment_id
            applied = True
            db.add(
                OrderEvent(
                    order_id=order.id,
                    event_type="PAYMENT_SUCCEEDED",
                    details={
                        "event_id": event_id,
                        "razorpay_payment_id": payment_id,
                    },
                )
            )
        elif order.razorpay_payment_id != payment_id:
            logger.error(
                "A second Razorpay payment was captured for order %s",
                order.id,
            )
            db.add(
                OrderEvent(
                    order_id=order.id,
                    event_type="DUPLICATE_PAYMENT_CAPTURED",
                    details={
                        "event_id": event_id,
                        "razorpay_payment_id": payment_id,
                    },
                )
            )

    db.add(WebhookEvent(event_id=event_id))
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return False
    return applied
