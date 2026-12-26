import asyncio
import hashlib
import hmac
import time
from decimal import Decimal
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.core.security import create_access_token
from app.db.models import (
    Base,
    DispatchOffer,
    MenuItem,
    Order,
    OrderItem,
    Restaurant,
    Rider,
    WebhookEvent,
    utcnow,
)
from app.db.session import get_db
from app.schemas import OrderCreate
from app.services.location_service import (
    DISPATCH_QUEUE_KEY,
    DISPATCH_QUEUED_KEY,
    READY_ORDERS_GEO_KEY,
    calculate_eta_seconds,
    distance_m,
    enqueue_nearby_ready_orders,
)
from app.services.order_service import create_order, transition_order
from app.services.payment_service import (
    create_razorpay_order,
    process_razorpay_webhook,
    process_webhook,
    verify_razorpay_signature,
    verify_signature,
)
from app.services.dispatch_worker import (
    accept_offer,
    dispatch_order,
    recover_dispatch_queue,
    worker_loop,
)
from app.services.surge_service import geohash_cell
from app.services.tracking_service import tracking_events


def test_distance_and_eta_are_nonnegative():
    assert distance_m(0, 0, 0, 0) == 0
    assert distance_m(0, 0, 0, 1) == pytest.approx(111_194, rel=0.01)
    order = Order(
        status="PICKED_UP",
        pickup_lat=0,
        pickup_lng=0,
        dropoff_lat=0,
        dropoff_lng=1,
        total=10,
        customer_id="c",
        restaurant_id="r",
    )
    assert calculate_eta_seconds(0, 1, order) == 0
    assert geohash_cell(37.7749, -122.4194) == "9q8yy"


def test_dispatch_worker_retries_initial_database_failure(monkeypatch):
    calls = []
    delays = []

    async def recover(*_args, **_kwargs):
        calls.append(True)
        if len(calls) == 1:
            raise OSError("network unreachable")
        raise asyncio.CancelledError

    async def sleep(seconds):
        delays.append(seconds)

    monkeypatch.setattr(
        "app.services.dispatch_worker.recover_dispatch_queue", recover
    )
    monkeypatch.setattr("app.services.dispatch_worker.asyncio.sleep", sleep)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(worker_loop(None, None))

    assert len(calls) == 2
    assert delays == [5]


def test_webhook_signature_raw_body_and_replay_window():
    timestamp = int(time.time())
    body = b'{"id":"evt-1","type":"payment.succeeded"}'
    digest = hmac.new(
        settings.webhook_secret.encode(),
        str(timestamp).encode() + b"." + body,
        hashlib.sha256,
    ).hexdigest()
    verify_signature(body, f"t={timestamp},v1={digest}", now=timestamp)
    with pytest.raises(HTTPException) as forged:
        verify_signature(body + b" ", f"t={timestamp},v1={digest}", now=timestamp)
    assert forged.value.status_code == 401
    with pytest.raises(HTTPException):
        verify_signature(body, f"t={timestamp - 301},v1={digest}", now=timestamp)


def test_razorpay_signature_verifies_the_raw_body(monkeypatch):
    secret = "razorpay-webhook-signature-test-secret"
    monkeypatch.setattr(settings, "razorpay_webhook_secret", secret)
    body = b'{"event":"payment.captured"}'
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

    verify_razorpay_signature(body, signature)
    with pytest.raises(HTTPException) as error:
        verify_razorpay_signature(body + b" ", signature)
    assert error.value.status_code == 401


@pytest.mark.asyncio
async def test_production_order_total_comes_from_menu_prices(db_session, monkeypatch):
    monkeypatch.setattr(settings, "app_env", "production")
    restaurant = Restaurant(name="Menu restaurant", lat=1, lng=1)
    db_session.add(restaurant)
    await db_session.flush()
    item = MenuItem(
        restaurant_id=restaurant.id,
        name="Meal",
        price="12.50",
        is_available=True,
    )
    db_session.add(item)
    await db_session.commit()

    payload = OrderCreate(
        restaurant_id=restaurant.id,
        items=[{"menu_item_id": item.id, "quantity": 2}],
        pickup_lat=1,
        pickup_lng=1,
        dropoff_lat=2,
        dropoff_lng=2,
    )
    order = await create_order(db_session, "customer-1", "menu-order", payload)

    assert str(order.total) == "25.00"
    line = await db_session.scalar(select(OrderItem).where(OrderItem.order_id == order.id))
    assert line is not None
    assert line.item_name == "Meal"
    assert str(line.line_total) == "25.00"

    item.is_available = False
    await db_session.commit()
    with pytest.raises(HTTPException) as unavailable:
        await create_order(
            db_session,
            "customer-2",
            "unavailable-order",
            payload,
        )
    assert unavailable.value.status_code == 422

    forged_total = payload.model_copy(update={"total": Decimal("0.01")})
    with pytest.raises(HTTPException) as error:
        await create_order(db_session, "customer-2", "forged-order", forged_total)
    assert error.value.status_code == 422


@pytest.mark.asyncio
async def test_razorpay_order_uses_server_total_in_paise(monkeypatch):
    monkeypatch.setattr(settings, "razorpay_key_id", "rzp_test_id")
    monkeypatch.setattr(settings, "razorpay_key_secret", "test-secret")
    order = Order(id="order-app-1", total=Decimal("10.50"))

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "id": "order_provider_1",
                "amount": 1050,
                "currency": "INR",
            }

    class FakeClient:
        def __init__(self, timeout):
            assert timeout == 10

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, url, auth, json):
            assert url == "https://api.razorpay.com/v1/orders"
            assert auth == ("rzp_test_id", "test-secret")
            assert json["amount"] == 1050
            assert json["currency"] == "INR"
            assert json["receipt"] == "order-app-1"
            return FakeResponse()

    monkeypatch.setattr("app.services.payment_service.httpx.AsyncClient", FakeClient)
    result = await create_razorpay_order(order)

    assert result["id"] == "order_provider_1"


@pytest.mark.asyncio
async def test_order_idempotency_and_payload_conflict(db_session):
    restaurant = Restaurant(name="Test", lat=1, lng=1)
    db_session.add(restaurant)
    await db_session.commit()
    payload = OrderCreate(
        restaurant_id=restaurant.id,
        total=12.5,
        pickup_lat=1,
        pickup_lng=1,
        dropoff_lat=2,
        dropoff_lng=2,
    )
    first = await create_order(db_session, "customer-1", "key-1", payload)
    same = await create_order(db_session, "customer-1", "key-1", payload)
    assert same.id == first.id
    changed = payload.model_copy(update={"total": Decimal("13.00")})
    with pytest.raises(HTTPException) as conflict:
        await create_order(db_session, "customer-1", "key-1", changed)
    assert conflict.value.status_code == 409
    assert conflict.value.error_code == "IDEMPOTENCY_CONFLICT"


@pytest.mark.asyncio
async def test_accept_requires_paid_order(db_session):
    restaurant = Restaurant(name="Test", lat=1, lng=1)
    db_session.add(restaurant)
    await db_session.commit()
    order = Order(
        customer_id="c",
        restaurant_id=restaurant.id,
        status="PLACED",
        payment_status="PENDING",
        total=10,
        pickup_lat=1,
        pickup_lng=1,
        dropoff_lat=2,
        dropoff_lng=2,
    )
    db_session.add(order)
    await db_session.commit()

    class RedisStub:
        async def publish(self, *_):
            return 1

    with pytest.raises(HTTPException) as error:
        await transition_order(
            db_session,
            RedisStub(),
            order.id,
            {"id": restaurant.id, "role": "restaurant"},
            "ACCEPTED",
        )
    assert error.value.status_code == 409
    assert error.value.error_code == "PAYMENT_REQUIRED"


@pytest.mark.asyncio
async def test_concurrent_idempotent_order_creation(tmp_path: Path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'race.db'}",
        connect_args={"timeout": 30},
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as setup:
        restaurant = Restaurant(name="Race restaurant", lat=1, lng=1)
        setup.add(restaurant)
        await setup.commit()
        restaurant_id = restaurant.id
    payload = OrderCreate(
        restaurant_id=restaurant_id,
        total=12.5,
        pickup_lat=1,
        pickup_lng=1,
        dropoff_lat=2,
        dropoff_lng=2,
    )

    async def create_once():
        async with factory() as session:
            return await create_order(session, "racing-customer", "same-key", payload)

    orders = await asyncio.gather(*(create_once() for _ in range(10)))
    assert len({order.id for order in orders}) == 1
    async with factory() as session:
        count = await session.scalar(select(func.count()).select_from(Order))
        assert count == 1
    await engine.dispose()


@pytest.mark.asyncio
async def test_payment_webhook_deduplicates_event(db_session):
    restaurant = Restaurant(name="Test", lat=1, lng=1)
    db_session.add(restaurant)
    await db_session.commit()
    order = await create_order(
        db_session,
        "customer-2",
        "payment-order",
        OrderCreate(
            restaurant_id=restaurant.id,
            total=14,
            pickup_lat=1,
            pickup_lng=1,
            dropoff_lat=2,
            dropoff_lng=2,
        ),
    )
    event = {
        "id": "evt-payment-1",
        "type": "payment.succeeded",
        "data": {"order_id": order.id, "amount": 14},
    }
    assert await process_webhook(db_session, event) is True
    assert await process_webhook(db_session, event) is False
    await db_session.refresh(order)
    assert order.payment_status == "PAID"
    assert await db_session.scalar(select(func.count()).select_from(WebhookEvent)) == 1


@pytest.mark.asyncio
async def test_razorpay_webhook_marks_paid_and_deduplicates(db_session):
    restaurant = Restaurant(name="Test", lat=1, lng=1)
    db_session.add(restaurant)
    await db_session.commit()
    order = await create_order(
        db_session,
        "customer-razorpay",
        "razorpay-payment-order",
        OrderCreate(
            restaurant_id=restaurant.id,
            total=Decimal("14.25"),
            pickup_lat=1,
            pickup_lng=1,
            dropoff_lat=2,
            dropoff_lng=2,
        ),
    )
    order.razorpay_order_id = "order_provider_1"
    await db_session.commit()
    event = {
        "event": "payment.captured",
        "payload": {
            "payment": {
                "entity": {
                    "id": "pay_provider_1",
                    "order_id": "order_provider_1",
                    "amount": 1425,
                    "currency": "INR",
                    "status": "captured",
                }
            }
        },
    }

    assert await process_razorpay_webhook(db_session, "event-razorpay-1", event) is True
    assert await process_razorpay_webhook(db_session, "event-razorpay-1", event) is False
    await db_session.refresh(order)
    assert order.payment_status == "PAID"
    assert order.razorpay_payment_id == "pay_provider_1"


@pytest.mark.asyncio
async def test_razorpay_webhook_rejects_amount_mismatch(db_session):
    restaurant = Restaurant(name="Test", lat=1, lng=1)
    db_session.add(restaurant)
    await db_session.commit()
    order = await create_order(
        db_session,
        "customer-razorpay-mismatch",
        "razorpay-payment-mismatch",
        OrderCreate(
            restaurant_id=restaurant.id,
            total=Decimal("14.25"),
            pickup_lat=1,
            pickup_lng=1,
            dropoff_lat=2,
            dropoff_lng=2,
        ),
    )
    order.razorpay_order_id = "order_provider_mismatch"
    await db_session.commit()
    event = {
        "event": "payment.captured",
        "payload": {
            "payment": {
                "entity": {
                    "id": "pay_provider_mismatch",
                    "order_id": "order_provider_mismatch",
                    "amount": 1424,
                    "currency": "INR",
                    "status": "captured",
                }
            }
        },
    }

    with pytest.raises(HTTPException) as error:
        await process_razorpay_webhook(
            db_session, "event-razorpay-mismatch", event
        )
    assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_payment_webhook_rejects_amount_mismatch(db_session):
    restaurant = Restaurant(name="Test", lat=1, lng=1)
    db_session.add(restaurant)
    await db_session.commit()
    order = await create_order(
        db_session,
        "customer-3",
        "payment-order-mismatch",
        OrderCreate(
            restaurant_id=restaurant.id,
            total=14,
            pickup_lat=1,
            pickup_lng=1,
            dropoff_lat=2,
            dropoff_lng=2,
        ),
    )
    event = {
        "id": "evt-payment-mismatch",
        "type": "payment.succeeded",
        "data": {"order_id": order.id, "amount": 13},
    }

    with pytest.raises(HTTPException) as mismatch:
        await process_webhook(db_session, event)

    assert mismatch.value.status_code == 409
    assert mismatch.value.error_code == "PAYMENT_AMOUNT_MISMATCH"
    await db_session.refresh(order)
    assert order.payment_status == "PENDING"
    assert await db_session.scalar(select(func.count()).select_from(WebhookEvent)) == 0


@pytest.mark.asyncio
async def test_nearby_rider_location_requeues_ready_orders():
    class RedisStub:
        def __init__(self):
            self.queued = []

        async def georadius(self, key, lng, lat, radius, **options):
            assert (key, lng, lat, radius, options["unit"]) == (
                READY_ORDERS_GEO_KEY,
                -122.4,
                37.7,
                20,
                "km",
            )
            return ["ready-order"]

        async def eval(
            self, _script, key_count, queued_key, queue_key, now, lease, *order_ids
        ):
            assert key_count == 2
            assert queued_key == DISPATCH_QUEUED_KEY
            for order_id in order_ids:
                self.queued.append((queue_key, order_id, now, lease))

    redis = RedisStub()
    await enqueue_nearby_ready_orders(redis, 37.7, -122.4)
    assert len(redis.queued) == 1
    assert redis.queued[0][:2] == (DISPATCH_QUEUE_KEY, "ready-order")


@pytest.mark.asyncio
async def test_recovery_requeues_ready_orders_without_live_offers(tmp_path: Path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'recovery.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    class RedisPipeline:
        def __init__(self, redis):
            self.redis = redis

        def geoadd(self, key, members):
            self.redis.geo_members[key] = members
            return self

        def rpush(self, key, value):
            self.redis.queued.append((key, value))
            return self

        async def execute(self):
            return []

    class RedisStub:
        def __init__(self):
            self.geo_members = {}
            self.queued = []

        def pipeline(self, **_):
            return RedisPipeline(self)

        async def eval(
            self, _script, key_count, _queued_key, queue_key, _now, _lease, *order_ids
        ):
            assert key_count == 2
            self.queued.extend((queue_key, order_id) for order_id in order_ids)

        async def zrem(self, *_):
            return 1

        async def georadius(self, *_args, **_kwargs):
            raise AssertionError("A live offer must prevent another dispatch attempt")

        async def zadd(self, *_):
            return 1

    async with factory() as session:
        restaurant = Restaurant(name="Recovery", lat=1, lng=1)
        rider = Rider(capacity=1)
        session.add_all((restaurant, rider))
        await session.flush()
        waiting = Order(
            customer_id="waiting-customer",
            restaurant_id=restaurant.id,
            status="READY",
            payment_status="PAID",
            total=10,
            pickup_lat=1,
            pickup_lng=1,
            dropoff_lat=2,
            dropoff_lng=2,
        )
        offered = Order(
            customer_id="offered-customer",
            restaurant_id=restaurant.id,
            status="READY",
            payment_status="PAID",
            total=10,
            pickup_lat=1,
            pickup_lng=1,
            dropoff_lat=2,
            dropoff_lng=2,
        )
        session.add_all((waiting, offered))
        await session.flush()
        session.add(
            DispatchOffer(
                order_id=offered.id,
                rider_id=rider.id,
                status="PENDING",
                expires_at=utcnow() + timedelta(seconds=30),
            )
        )
        await session.commit()
        waiting_id, offered_id = waiting.id, offered.id

    redis = RedisStub()
    await recover_dispatch_queue(factory, redis, force=True)
    assert redis.queued == [(DISPATCH_QUEUE_KEY, waiting_id)]
    assert len(redis.geo_members[READY_ORDERS_GEO_KEY]) == 6
    await dispatch_order(factory, redis, offered_id)
    await engine.dispose()


@pytest.mark.asyncio
async def test_offer_acceptance_enforces_rider_capacity(tmp_path: Path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'offers.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    class RedisStub:
        def __init__(self):
            self.members = set()
            self.queued = []

        async def sadd(self, _key, value):
            self.members.add(value)

        async def publish(self, *_):
            return 1

        async def rpush(self, _key, value):
            self.queued.append(value)

        async def zrem(self, *_):
            return 1
        
        async def zadd(self, *_):
            return 1

    redis = RedisStub()
    async with factory() as session:
        restaurant = Restaurant(name="Offers", lat=1, lng=1)
        rider = Rider(capacity=1, active_order_count=0)
        session.add_all((restaurant, rider))
        await session.flush()
        orders = [
            Order(
                customer_id=f"customer-{index}",
                restaurant_id=restaurant.id,
                status="READY",
                payment_status="PAID",
                total=10,
                pickup_lat=1,
                pickup_lng=1,
                dropoff_lat=2,
                dropoff_lng=2,
            )
            for index in range(2)
        ]
        session.add_all(orders)
        await session.flush()
        offers = [
            DispatchOffer(
                order_id=order.id,
                rider_id=rider.id,
                status="PENDING",
                expires_at=utcnow() + timedelta(seconds=30),
            )
            for order in orders
        ]
        session.add_all(offers)
        await session.commit()
        rider_id, order_ids = rider.id, [order.id for order in orders]
        offer_ids = [offer.id for offer in offers]

    accepted = await accept_offer(factory, redis, rider_id, offer_ids[0])
    assert accepted["order_id"] == order_ids[0]
    with pytest.raises(HTTPException) as full:
        await accept_offer(factory, redis, rider_id, offer_ids[1])
    assert full.value.status_code == 409
    assert full.value.error_code == "RIDER_AT_CAPACITY"
    assert redis.members == {order_ids[0]}
    async with factory() as session:
        rider = await session.get(Rider, rider_id)
        assert rider.active_order_count == 1
    await engine.dispose()


@pytest.mark.asyncio
async def test_late_offer_acceptance_requeues_order(tmp_path: Path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'expired.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    class RedisStub:
        def __init__(self):
            self.queued = []

        async def eval(
            self, _script, key_count, _queued_key, queue_key, _now, _lease, *order_ids
        ):
            assert key_count == 2
            self.queued.extend((queue_key, order_id) for order_id in order_ids)

        async def zrem(self, *_):
            return 1

    redis = RedisStub()
    async with factory() as session:
        restaurant = Restaurant(name="Expired offer", lat=1, lng=1)
        rider = Rider(capacity=1)
        session.add_all((restaurant, rider))
        await session.flush()
        order = Order(
            customer_id="expired-customer",
            restaurant_id=restaurant.id,
            status="READY",
            payment_status="PAID",
            total=10,
            pickup_lat=1,
            pickup_lng=1,
            dropoff_lat=2,
            dropoff_lng=2,
        )
        session.add(order)
        await session.flush()
        offer = DispatchOffer(
            order_id=order.id,
            rider_id=rider.id,
            status="PENDING",
            expires_at=utcnow() - timedelta(seconds=1),
        )
        session.add(offer)
        await session.commit()
        rider_id, order_id, offer_id = rider.id, order.id, offer.id

    with pytest.raises(HTTPException) as expired:
        await accept_offer(factory, redis, rider_id, offer_id)

    assert expired.value.status_code == 409
    assert expired.value.error_code == "OFFER_EXPIRED"
    assert redis.queued == [(DISPATCH_QUEUE_KEY, order_id)]
    await engine.dispose()


@pytest.mark.asyncio
async def test_sse_stream_yields_snapshot_and_live_events():
    class PubSubStub:
        def __init__(self):
            self.messages = [
                {
                    "type": "message",
                    "data": '{"event":"location_update","rider_location":{"lat":1,"lng":2}}',
                },
                {
                    "type": "message",
                    "data": '{"event":"eta_update","eta_seconds":90}',
                },
            ]
            self.unsubscribed = False

        async def subscribe(self, *_):
            return None

        async def get_message(self, **_):
            return self.messages.pop(0)

        async def unsubscribe(self, *_):
            self.unsubscribed = True

        async def aclose(self):
            return None

    class RedisStub:
        def __init__(self):
            self.pubsub_client = PubSubStub()

        def pubsub(self):
            return self.pubsub_client

    redis = RedisStub()
    stream = tracking_events(
        redis,
        "order-1",
        {"status": "READY", "rider_location": None, "eta_seconds": None},
    )
    assert "event: snapshot" in await anext(stream)
    assert "event: location_update" in await anext(stream)
    assert "event: eta_update" in await anext(stream)
    await stream.aclose()
    assert redis.pubsub_client.unsubscribed


def test_order_api_contract_and_error_shape(tmp_path: Path, monkeypatch):
    from app.main import app

    class RedisPipeline:
        def zadd(self, *_):
            return self

        def zremrangebyscore(self, *_):
            return self

        def expire(self, *_):
            return self

        def zcard(self, *_):
            return self

        async def execute(self):
            return [1, 0]

    class RedisStub:
        def pipeline(self, **_):
            return RedisPipeline()

        async def time(self):
            return [int(time.time()), 0]

    async def exercise_api():
        engine = create_async_engine(
            f"sqlite+aiosqlite:///{tmp_path / 'api.db'}"
        )
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            restaurant = Restaurant(name="API restaurant", lat=1, lng=1)
            session.add(restaurant)
            await session.commit()
            restaurant_id = restaurant.id

        async def override_db():
            async with factory() as session:
                yield session

        app.dependency_overrides[get_db] = override_db
        monkeypatch.setattr(settings, "rate_limit_enabled", False)
        previous_redis = getattr(app.state, "redis", None)
        app.state.redis = RedisStub()
        client = TestClient(app)
        try:
            token = create_access_token("api-customer", "customer")
            headers = {
                "Authorization": f"Bearer {token}",
                "Idempotency-Key": "api-key-1",
            }
            payload = {
                "restaurant_id": restaurant_id,
                "total": 25,
                "pickup_lat": 1,
                "pickup_lng": 1,
                "dropoff_lat": 2,
                "dropoff_lng": 2,
            }
            first = client.post("/api/orders", headers=headers, json=payload)
            assert first.status_code == 201
            assert {"id", "status", "total"} <= first.json().keys()
            assert first.json()["status"] == "PLACED"
            assert first.json()["payment_status"] == "PENDING"
            repeated = client.post("/api/orders", headers=headers, json=payload)
            assert repeated.json()["id"] == first.json()["id"]
            changed = {**payload, "total": 30}
            conflict = client.post("/api/orders", headers=headers, json=changed)
            assert conflict.status_code == 409
            assert conflict.json() == {
                "error": {
                    "code": "IDEMPOTENCY_CONFLICT",
                    "message": "Idempotency key was used with another payload",
                    "details": None,
                }
            }
            missing = client.get(
                "/api/orders/not-found",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert missing.status_code == 404
            assert missing.json() == {
                "error": {
                    "code": "NOT_FOUND",
                    "message": "Order not found",
                    "details": None,
                }
            }
        finally:
            client.close()
            app.dependency_overrides.clear()
            if previous_redis is not None:
                app.state.redis = previous_redis
            else:
                del app.state.redis
            await engine.dispose()

    import asyncio

    asyncio.run(exercise_api())
