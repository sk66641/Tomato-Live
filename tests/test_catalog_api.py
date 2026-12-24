import asyncio

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.core.security import create_access_token
from app.db.models import Base, MenuItem, Restaurant
from app.db.session import get_db
from app.main import app


def test_admin_catalog_permissions_and_price_updates(tmp_path, monkeypatch):
    async def exercise_api():
        engine = create_async_engine(
            f"sqlite+aiosqlite:///{tmp_path / 'catalog-api.db'}"
        )
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            session.add(
                Restaurant(
                    id="restaurant-1",
                    name="Catalog restaurant",
                    lat=1,
                    lng=1,
                )
            )
            await session.commit()

        async def override_db():
            async with factory() as session:
                yield session

        previous_overrides = app.dependency_overrides.copy()
        previous_redis = getattr(app.state, "redis", None)
        app.dependency_overrides[get_db] = override_db
        app.state.redis = object()
        monkeypatch.setattr(settings, "supabase_url", None)
        monkeypatch.setattr(settings, "rate_limit_enabled", False)
        client = TestClient(app)
        try:
            customer_token = create_access_token("customer-1", "customer")
            forbidden = client.post(
                "/api/admin/restaurants/restaurant-1/menu",
                headers={"Authorization": f"Bearer {customer_token}"},
                json={"name": "Soup", "price": "12.50"},
            )
            assert forbidden.status_code == 403

            admin_token = create_access_token("admin-1", "admin")
            headers = {"Authorization": f"Bearer {admin_token}"}
            created = client.post(
                "/api/admin/restaurants/restaurant-1/menu",
                headers=headers,
                json={"name": "Soup", "price": "12.50"},
            )
            assert created.status_code == 201
            item_id = created.json()["id"]
            assert created.json()["price"] == 12.5

            updated = client.patch(
                f"/api/admin/menu/{item_id}",
                headers=headers,
                json={"price": "13.25"},
            )
            assert updated.status_code == 200
            assert updated.json()["price"] == 13.25

            null_price = client.patch(
                f"/api/admin/menu/{item_id}",
                headers=headers,
                json={"price": None},
            )
            assert null_price.status_code == 422

            public_menu = client.get("/restaurants/restaurant-1/menu")
            assert public_menu.status_code == 200
            assert public_menu.json()[0]["price"] == 13.25
        finally:
            client.close()
            app.dependency_overrides.clear()
            app.dependency_overrides.update(previous_overrides)
            if previous_redis is not None:
                app.state.redis = previous_redis
            else:
                del app.state.redis
            await engine.dispose()

    asyncio.run(exercise_api())
