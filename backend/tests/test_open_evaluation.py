import asyncio
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.routes import payments
from app.core import security
from app.core.config import settings
from app.core.evaluation import (
    EVALUATION_MENU_ITEM_IDS,
    EVALUATION_RESTAURANT_ID,
    EVALUATION_RIDER_ID,
    evaluation_participant_key,
)
from app.db.models import (
    Base,
    EvaluationParticipant,
    DispatchOffer,
    MenuItem,
    Restaurant,
    Rider,
    utcnow,
)
from app.db.session import get_db
from app.main import app
from app.seed_evaluation import seed_evaluation_data
from app.services import evaluation_service


def test_evaluation_seed_is_idempotent_and_requires_open_evaluation(tmp_path, monkeypatch):
    async def exercise_seed():
        engine = create_async_engine(
            f"sqlite+aiosqlite:///{tmp_path / 'evaluation-seed.db'}"
        )
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        monkeypatch.setattr(settings, "open_evaluation", True)
        monkeypatch.setattr("app.seed_evaluation.SessionLocal", factory)
        try:
            await seed_evaluation_data()
            await seed_evaluation_data()
            async with factory() as db:
                assert await db.scalar(
                    select(func.count()).select_from(Restaurant)
                ) == 2
                assert await db.scalar(
                    select(func.count()).select_from(MenuItem)
                ) == 3
                assert await db.scalar(
                    select(func.count()).select_from(Rider)
                ) == 1
            monkeypatch.setattr(settings, "open_evaluation", False)
            with pytest.raises(RuntimeError, match="OPEN_EVALUATION=true"):
                await seed_evaluation_data()
        finally:
            await engine.dispose()

    asyncio.run(exercise_seed())


class FakePipeline:
    def __init__(self):
        self.commands = []

    def __getattr__(self, name):
        def queue(*args, **kwargs):
            self.commands.append((name, args, kwargs))
            return self

        return queue

    async def execute(self):
        if any(command[0] == "zcard" for command in self.commands):
            return [1, 0, True, 1, 1]
        return [True] * len(self.commands)


class FakeRedis:
    def pipeline(self, **kwargs):
        if kwargs.get("transaction", True) is not True:
            raise AssertionError("Evaluation workflow expects transactional Redis pipelines")
        return FakePipeline()

    async def time(self):
        return (1_800_000_000, 0)

    async def eval(self, *_args):
        return int(bool(_args))

    async def zrem(self, _key, *members):
        return len(members) if _key else 0

    async def srem(self, _key, *members):
        return len(members) if _key else 0

    async def sadd(self, _key, *members):
        return len(members) if _key else 0

    async def publish(self, channel, message):
        return int(bool(channel and message))


def test_open_evaluation_full_workflow_and_access_controls(tmp_path, monkeypatch):
    async def exercise_api():
        engine = create_async_engine(
            f"sqlite+aiosqlite:///{tmp_path / 'evaluation-mode.db'}"
        )
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as db:
            db.add_all(
                [
                    Restaurant(
                        id=EVALUATION_RESTAURANT_ID,
                        name="Evaluation Kitchen",
                        lat=12.9716,
                        lng=77.5946,
                    ),
                    MenuItem(
                        id=EVALUATION_MENU_ITEM_IDS[0],
                        restaurant_id=EVALUATION_RESTAURANT_ID,
                        name="Evaluation meal",
                        price=220,
                    ),
                    Rider(
                        id=EVALUATION_RIDER_ID,
                        capacity=2,
                        active_order_count=0,
                    ),
                ]
            )
            await db.commit()

        async def override_db():
            async with factory() as db:
                yield db

        previous_overrides = app.dependency_overrides.copy()
        previous_state = {
            key: getattr(app.state, key, None)
            for key in ("redis", "session_factory")
        }
        monkeypatch.setattr(settings, "open_evaluation", True)
        monkeypatch.setattr(settings, "supabase_url", None)
        monkeypatch.setattr(settings, "jwt_secret", "evaluation-test-secret-that-is-long-enough")
        monkeypatch.setattr(settings, "rate_limit_enabled", False)
        monkeypatch.setattr(evaluation_service, "SessionLocal", factory)

        async def reject_live_payment(order):
            raise AssertionError(
                f"Evaluation mode attempted live payment for order {order.id}"
            )

        monkeypatch.setattr(
            payments,
            "create_razorpay_order",
            reject_live_payment,
        )
        app.dependency_overrides[get_db] = override_db
        app.state.redis = FakeRedis()
        app.state.session_factory = factory
        client = TestClient(app)
        try:
            token = security.create_access_token("participant-1", "customer")
            headers = {"Authorization": f"Bearer {token}"}
            customer_evaluation_id = None

            for workspace, evaluation_id in (
                ("customer", None),
                ("restaurant", EVALUATION_RESTAURANT_ID),
                ("rider", EVALUATION_RIDER_ID),
                ("admin", "00000000-0000-4000-8000-000000000004"),
            ):
                response = client.get(
                    "/api/me",
                    headers=headers | {"X-Tomato-Workspace": workspace},
                )
                assert response.status_code == 200
                if workspace == "customer":
                    customer_evaluation_id = response.json()["id"]
                    assert customer_evaluation_id != security.decode_access_token(
                        security.create_access_token("participant-2", "customer")
                    )["id"]
                else:
                    assert response.json()["id"] == evaluation_id
                assert response.json()["evaluation_access"] is True
                assert set(response.json()["roles"]) == {
                    "customer",
                    "restaurant",
                    "rider",
                    "admin",
                }

            customer_headers = headers | {"X-Tomato-Workspace": "customer"}
            placed = client.post(
                "/api/orders",
                headers=customer_headers | {"Idempotency-Key": "evaluation-order-1"},
                json={
                    "restaurant_id": EVALUATION_RESTAURANT_ID,
                    "items": [{"menu_item_id": EVALUATION_MENU_ITEM_IDS[0], "quantity": 1}],
                    "pickup_lat": 12.9716,
                    "pickup_lng": 77.5946,
                    "dropoff_lat": 12.972,
                    "dropoff_lng": 77.595,
                },
            )
            assert placed.status_code == 201, placed.text
            order_id = placed.json()["id"]
            assert placed.json()["is_evaluation"] is True
            assert placed.json()["total"] == 220

            payment_order = client.post(
                "/api/payments/orders",
                headers=customer_headers,
                json={"order_id": order_id},
            )
            assert payment_order.status_code == 200
            assert payment_order.json()["simulated"] is True
            completed = client.post(
                "/api/payments/evaluation/complete",
                headers=customer_headers,
                json={"order_id": order_id},
            )
            assert completed.status_code == 200
            assert completed.json() == {"paid": True, "simulated": True}
            assert client.post("/api/payments/webhook").status_code == 404

            restaurant_headers = headers | {"X-Tomato-Workspace": "restaurant"}
            accepted = client.post(
                f"/api/orders/{order_id}/status",
                headers=restaurant_headers,
                json={"status": "ACCEPTED"},
            )
            assert accepted.status_code == 200, accepted.text
            ready = client.post(
                f"/api/orders/{order_id}/status",
                headers=restaurant_headers,
                json={"status": "READY"},
            )
            assert ready.status_code == 200, ready.text

            offer_id = "evaluation-offer-1"
            async with factory() as db:
                db.add(
                    DispatchOffer(
                        id=offer_id,
                        order_id=order_id,
                        rider_id=EVALUATION_RIDER_ID,
                        status="PENDING",
                        expires_at=utcnow() + timedelta(seconds=30),
                    )
                )
                await db.commit()

            rider_headers = headers | {"X-Tomato-Workspace": "rider"}
            accepted_offer = client.post(
                f"/api/riders/{EVALUATION_RIDER_ID}/offers/{offer_id}/accept",
                headers=rider_headers,
            )
            assert accepted_offer.status_code == 200, accepted_offer.text
            for status in ("PICKED_UP", "DELIVERED"):
                updated = client.post(
                    f"/api/orders/{order_id}/status",
                    headers=rider_headers,
                    json={"status": status},
                )
                assert updated.status_code == 200, updated.text

            history = client.get("/api/orders", headers=customer_headers)
            assert history.status_code == 200
            assert history.json()[0]["id"] == order_id
            assert history.json()[0]["status"] == "DELIVERED"
            admin_headers = headers | {"X-Tomato-Workspace": "admin"}
            admin_orders = client.get("/api/orders", headers=admin_headers)
            assert admin_orders.status_code == 200
            assert any(order["id"] == order_id for order in admin_orders.json())
            admin_menu = client.get(
                f"/api/admin/restaurants/{EVALUATION_RESTAURANT_ID}/menu",
                headers=admin_headers,
            )
            assert admin_menu.status_code == 200
            updated_menu_item = client.patch(
                f"/api/admin/menu/{EVALUATION_MENU_ITEM_IDS[0]}",
                headers=admin_headers,
                json={"name": "Evaluation meal updated", "price": "225.00"},
            )
            assert updated_menu_item.status_code == 200
            assert updated_menu_item.json()["name"] == "Evaluation meal updated"
            assert updated_menu_item.json()["price"] == 225
            created_admin_menu = client.post(
                f"/api/admin/restaurants/{EVALUATION_RESTAURANT_ID}/menu",
                headers=admin_headers,
                json={"name": "Temporary evaluation item", "price": "99.00"},
            )
            assert created_admin_menu.status_code == 201
            deleted_admin_menu = client.delete(
                f"/api/admin/menu/{created_admin_menu.json()['id']}",
                headers=admin_headers,
            )
            assert deleted_admin_menu.status_code == 204
            disabled_restaurant = client.patch(
                f"/api/admin/restaurants/{EVALUATION_RESTAURANT_ID}",
                headers=admin_headers,
                json={"is_active": False},
            )
            assert disabled_restaurant.status_code == 200
            assert all(
                restaurant["id"] != EVALUATION_RESTAURANT_ID
                for restaurant in client.get(
                    "/restaurants", headers=customer_headers
                ).json()
            )
            assert client.patch(
                f"/api/admin/restaurants/{EVALUATION_RESTAURANT_ID}",
                headers=admin_headers,
                json={"is_active": True},
            ).status_code == 200
            assert client.patch(
                f"/api/admin/riders/{EVALUATION_RIDER_ID}",
                headers=admin_headers,
                json={"is_active": False},
            ).status_code == 200
            assert client.get(
                f"/api/riders/{EVALUATION_RIDER_ID}/offers",
                headers=rider_headers,
            ).status_code == 403
            assert client.patch(
                f"/api/admin/riders/{EVALUATION_RIDER_ID}",
                headers=admin_headers,
                json={"is_active": True},
            ).status_code == 200
            assert client.post(
                "/api/workspace-applications/restaurant",
                headers=customer_headers,
                json={"restaurant_name": "Not allowed", "lat": 1, "lng": 1},
            ).status_code == 404

            evaluation_participants = client.get("/api/admin/evaluation-participants", headers=admin_headers)
            assert evaluation_participants.status_code == 200
            other_key = evaluation_participant_key("participant-2", settings.jwt_secret)
            disabled = client.patch(
                f"/api/admin/evaluation-participants/{other_key}",
                headers=admin_headers,
                json={"is_active": False},
            )
            assert disabled.status_code == 404
            other_token = security.create_access_token("participant-2", "customer")
            other_me = client.get(
                "/api/me",
                headers={"Authorization": f"Bearer {other_token}"},
            )
            assert other_me.status_code == 200
            assert other_me.json()["id"] != customer_evaluation_id
            assert client.get(
                "/api/orders",
                headers={"Authorization": f"Bearer {other_token}"},
            ).json() == []
            other_key = evaluation_participant_key("participant-2", settings.jwt_secret)
            disabled = client.patch(
                f"/api/admin/evaluation-participants/{other_key}",
                headers=admin_headers,
                json={"is_active": False},
            )
            assert disabled.status_code == 200
            denied = client.get(
                "/api/me",
                headers={"Authorization": f"Bearer {other_token}"},
            )
            assert denied.status_code == 403

            async with factory() as db:
                stored_user = await db.get(EvaluationParticipant, other_key)
                assert stored_user is not None
                assert stored_user.is_active is False
        finally:
            client.close()
            app.dependency_overrides.clear()
            app.dependency_overrides.update(previous_overrides)
            for key, value in previous_state.items():
                if value is None:
                    if hasattr(app.state, key):
                        delattr(app.state, key)
                else:
                    setattr(app.state, key, value)
            await engine.dispose()

    asyncio.run(exercise_api())
