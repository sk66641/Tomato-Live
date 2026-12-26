import json

from datetime import datetime, timezone

from openai import AsyncOpenAI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.models import DispatchOffer, Order, OrderEvent, SupportClassification

DELAY_REASONS = {
    "ON_TIME",
    "PAYMENT_PENDING",
    "RESTAURANT_PREP_DELAY",
    "NO_RIDER_AVAILABLE",
    "DISPATCH_TIMEOUT_RETRIES",
    "PICKUP_DELAY",
    "TRANSIT_DELAY",
    "RIDER_OFFLINE",
}


async def classify_order_delay(db: AsyncSession, redis, order: Order) -> str:
    age_seconds = (
        datetime.now(timezone.utc) - order.created_at.replace(tzinfo=timezone.utc)
    ).total_seconds()
    if order.payment_status != "PAID":
        reason = "PAYMENT_PENDING"
    elif order.status in {"PLACED", "ACCEPTED"} and age_seconds > 1200:
        reason = "RESTAURANT_PREP_DELAY"
    elif order.status == "READY" and order.rider_id is None:
        expired = await db.scalar(
            select(DispatchOffer.id)
            .where(
                DispatchOffer.order_id == order.id,
                DispatchOffer.status == "EXPIRED",
            )
            .limit(1)
        )
        reason = "DISPATCH_TIMEOUT_RETRIES" if expired else "NO_RIDER_AVAILABLE"
    elif order.rider_id and not await redis.exists(f"rider:alive:{order.rider_id}"):
        reason = "RIDER_OFFLINE"
    elif order.status == "READY" and order.rider_id:
        location = await redis.hgetall(f"rider:loc:{order.rider_id}")
        if location:
            from app.services.location_service import distance_m

            away = distance_m(
                float(location["lat"]),
                float(location["lng"]),
                order.pickup_lat,
                order.pickup_lng,
            )
            reason = "PICKUP_DELAY" if away > 1000 else "ON_TIME"
        else:
            reason = "RIDER_OFFLINE"
    elif order.status == "PICKED_UP":
        live_eta = await redis.get(f"order:{order.id}:eta")
        eta = int(live_eta) if live_eta is not None else order.eta_seconds or 0
        reason = "TRANSIT_DELAY" if eta > 1800 else "ON_TIME"
    else:
        reason = "ON_TIME"
    order.delay_reason = reason
    db.add(SupportClassification(order_id=order.id, delay_reason=reason))
    db.add(
        OrderEvent(
            order_id=order.id,
            event_type="DELAY_CLASSIFIED",
            details={"delay_reason": reason},
        )
    )
    await db.commit()
    return reason


async def answer_question(
    db: AsyncSession, redis, order: Order, question: str
) -> dict:
    reason = await classify_order_delay(db, redis, order)
    live_eta = await redis.get(f"order:{order.id}:eta")
    eta_seconds = int(live_eta) if live_eta is not None else order.eta_seconds
    if not settings.open_evaluation and (
        settings.openai_api_key or settings.gemini_api_key
    ):
        answer = await _grounded_model_answer(db, redis, order, question, reason)
        location = (
            await redis.hgetall(f"rider:loc:{order.rider_id}") or None
            if order.rider_id
            and await redis.exists(f"rider:alive:{order.rider_id}")
            else None
        )
        return {
            "answer": answer,
            "order_id": order.id,
            "status": order.status,
            "eta_seconds": eta_seconds,
            "rider_location": location,
            "delay_reason": reason,
        }
    if "where" in question.lower():
        if order.rider_id is None:
            answer = f"Order {order.id} is {order.status.lower()} and has no assigned rider."
            location = None
        else:
            location = (
                await redis.hgetall(f"rider:loc:{order.rider_id}") or None
                if await redis.exists(f"rider:alive:{order.rider_id}")
                else None
            )
            answer = (
                f"Order {order.id} is {order.status.lower()}; "
                f"current ETA is {eta_seconds if eta_seconds is not None else 'unavailable'} seconds."
            )
    elif "late" in question.lower() or "delay" in question.lower():
        answer = f"Current delay classification: {reason}."
        location = None
    else:
        answer = (
            f"Order {order.id} status is {order.status}; "
            f"ETA is {eta_seconds if eta_seconds is not None else 'unavailable'} seconds."
        )
        location = None
    return {
        "answer": answer,
        "order_id": order.id,
        "status": order.status,
        "eta_seconds": eta_seconds,
        "rider_location": location,
        "delay_reason": reason,
    }


async def _grounded_model_answer(
    db: AsyncSession, redis, order: Order, question: str, reason: str
) -> str:
    async with AsyncOpenAI(
        api_key=settings.openai_api_key or settings.gemini_api_key,
        base_url=(
            "https://generativelanguage.googleapis.com/v1beta/openai/"
            if settings.gemini_api_key and not settings.openai_api_key
            else None
        ),
    ) as client:
        tools = [
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": description,
                    "parameters": {
                        "type": "object",
                        "properties": {},
                        "required": [],
                    },
                },
            }
            for name, description in (
                ("get_order_status", "Read current order status and payment state."),
                ("get_order_timeline", "Read the persisted order event timeline."),
                ("get_rider_eta", "Read current ETA and rider location."),
                ("get_dispatch_attempts", "Read dispatch offers and their statuses."),
            )
        ]
        messages = [
            {
                "role": "system",
                "content": (
                    "Answer only from tool results. Never infer or invent an order "
                    "status, location, or ETA. If a fact is absent, say it is unavailable. "
                    f"The deterministic operations classification is {reason}."
                ),
            },
            {"role": "user", "content": question},
        ]
        model = (
            "gemini-2.0-flash"
            if settings.gemini_api_key and not settings.openai_api_key
            else "gpt-4o-mini"
        )
        for iteration in range(4):
            response = await client.chat.completions.create(
                model=model,
                messages=messages,
                tools=tools,
                tool_choice=(
                    {
                        "type": "function",
                        "function": {"name": "get_order_status"},
                    }
                    if iteration == 0
                    else "auto"
                ),
            )
            message = response.choices[0].message
            if not message.tool_calls:
                return message.content or "The requested order facts are unavailable."
            messages.append(message.model_dump(exclude_none=True))
            for call in message.tool_calls:
                result = await _read_support_tool(
                    db, redis, order, call.function.name
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": json.dumps(result),
                    }
                )
    return "I could not produce a grounded answer from the available order data."


async def _read_support_tool(db: AsyncSession, redis, order: Order, name: str) -> dict:
    if name == "get_order_status":
        live_eta = await redis.get(f"order:{order.id}:eta")
        return {
            "order_id": order.id,
            "status": order.status,
            "payment_status": order.payment_status,
            "eta_seconds": int(live_eta) if live_eta is not None else order.eta_seconds,
            "delay_reason": order.delay_reason,
        }
    if name == "get_order_timeline":
        events = await db.scalars(
            select(OrderEvent)
            .where(OrderEvent.order_id == order.id)
            .order_by(OrderEvent.created_at)
        )
        return {
            "events": [
                {
                    "event_type": item.event_type,
                    "details": item.details,
                    "created_at": item.created_at.isoformat(),
                }
                for item in events
            ]
        }
    if name == "get_rider_eta":
        location = (
            await redis.hgetall(f"rider:loc:{order.rider_id}")
            if order.rider_id
            and await redis.exists(f"rider:alive:{order.rider_id}")
            else {}
        )
        live_eta = await redis.get(f"order:{order.id}:eta")
        return {
            "rider_id": order.rider_id,
            "location": location or None,
            "eta_seconds": int(live_eta) if live_eta is not None else order.eta_seconds,
        }
    if name == "get_dispatch_attempts":
        offers = await db.scalars(
            select(DispatchOffer)
            .where(DispatchOffer.order_id == order.id)
            .order_by(DispatchOffer.created_at)
        )
        return {
            "attempts": [
                {"rider_id": item.rider_id, "status": item.status}
                for item in offers
            ]
        }
    return {"error": "Unsupported support tool"}
