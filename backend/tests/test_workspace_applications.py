import asyncio

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.routes import workspaces
from app.core.config import settings
from app.core.security import create_access_token
from app.db.models import Base, Restaurant, Rider, WorkspaceApplication
from app.db.session import get_db
from app.main import app


def test_workspace_application_review_and_owner_isolation(tmp_path, monkeypatch):
    async def exercise_api():
        engine = create_async_engine(
            f"sqlite+aiosqlite:///{tmp_path / 'workspace-applications.db'}"
        )
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)

        async def override_db():
            async with factory() as session:
                yield session

        async def allow_supabase_role_update(_user_id, _workspace):
            return None

        previous_overrides = app.dependency_overrides.copy()
        previous_redis = getattr(app.state, "redis", None)
        app.dependency_overrides[get_db] = override_db
        app.state.redis = object()
        monkeypatch.setattr(settings, "supabase_url", None)
        monkeypatch.setattr(settings, "rate_limit_enabled", False)
        monkeypatch.setattr(
            workspaces, "grant_workspace_role", allow_supabase_role_update
        )
        client = TestClient(app)
        try:
            applicant_headers = {
                "Authorization": f"Bearer {create_access_token('owner-1', 'customer')}",
                "X-Tomato-Workspace": "customer",
            }
            other_headers = {
                "Authorization": f"Bearer {create_access_token('owner-2', 'customer')}",
                "X-Tomato-Workspace": "customer",
            }
            submitted = client.post(
                "/api/workspace-applications/restaurant",
                headers=applicant_headers,
                json={
                    "restaurant_name": "Owner One Cafe",
                    "lat": 12.9,
                    "lng": 77.6,
                },
            )
            assert submitted.status_code == 201
            assert submitted.json()["status"] == "pending"

            other_applications = client.get(
                "/api/workspace-applications/mine",
                headers=other_headers,
            )
            assert other_applications.status_code == 200
            assert other_applications.json() == []

            forbidden_list = client.get(
                "/api/admin/workspace-applications",
                headers=applicant_headers,
            )
            assert forbidden_list.status_code == 403

            admin_headers = {
                "Authorization": f"Bearer {create_access_token('admin-1', 'admin')}",
                "X-Tomato-Workspace": "admin",
            }
            pending = client.get(
                "/api/admin/workspace-applications?status=pending",
                headers=admin_headers,
            )
            assert pending.status_code == 200
            application_id = pending.json()[0]["id"]

            reviewed = client.post(
                f"/api/admin/workspace-applications/{application_id}/review",
                headers=admin_headers,
                json={"decision": "approved"},
            )
            assert reviewed.status_code == 200
            assert reviewed.json()["status"] == "approved"

            owner_headers = {
                "Authorization": f"Bearer {create_access_token('owner-1', 'restaurant')}",
                "X-Tomato-Workspace": "restaurant",
            }
            created_item = client.post(
                "/restaurants/owner-1/menu",
                headers=owner_headers,
                json={"name": "Soup", "price": "12.50"},
            )
            assert created_item.status_code == 201
            item_id = created_item.json()["id"]
            hidden = client.patch(
                f"/restaurants/owner-1/menu/{item_id}",
                headers=owner_headers,
                json={"is_available": False},
            )
            assert hidden.status_code == 200
            public_menu = client.get("/restaurants/owner-1/menu")
            assert public_menu.status_code == 200
            assert public_menu.json() == []
            owner_menu = client.get(
                "/restaurants/owner-1/menu",
                headers=owner_headers,
            )
            assert owner_menu.status_code == 200
            assert owner_menu.json()[0]["is_available"] is False

            async with factory() as session:
                restaurant = await session.get(Restaurant, "owner-1")
                application = await session.scalar(
                    select(WorkspaceApplication).where(
                        WorkspaceApplication.id == application_id
                    )
                )
                assert restaurant is not None
                assert restaurant.name == "Owner One Cafe"
                assert application is not None
                assert application.reviewed_by == "admin-1"

            wrong_owner = client.patch(
                "/restaurants/owner-1",
                headers={
                    "Authorization": f"Bearer {create_access_token('owner-2', 'restaurant')}",
                    "X-Tomato-Workspace": "restaurant",
                },
                json={"name": "Unauthorized edit"},
            )
            assert wrong_owner.status_code == 403, wrong_owner.text

            wrong_menu_owner = client.patch(
                f"/restaurants/owner-1/menu/{item_id}",
                headers={
                    "Authorization": f"Bearer {create_access_token('owner-2', 'restaurant')}",
                    "X-Tomato-Workspace": "restaurant",
                },
                json={"price": "1.00"},
            )
            assert wrong_menu_owner.status_code == 403

            rider_application = client.post(
                "/api/workspace-applications/rider",
                headers=other_headers,
                json={"vehicle_type": "Motorcycle"},
            )
            assert rider_application.status_code == 201
            assert rider_application.json()["status"] == "pending"
            rider_application_id = rider_application.json()["id"]
            rejected = client.post(
                f"/api/admin/workspace-applications/{rider_application_id}/review",
                headers=admin_headers,
                json={"decision": "rejected", "review_notes": "Please verify documents."},
            )
            assert rejected.status_code == 200
            assert rejected.json()["status"] == "rejected"

            resubmitted = client.post(
                "/api/workspace-applications/rider",
                headers=other_headers,
                json={"vehicle_type": "Bicycle"},
            )
            assert resubmitted.status_code == 201
            assert resubmitted.json()["status"] == "pending"
            rider_approved = client.post(
                f"/api/admin/workspace-applications/{rider_application_id}/review",
                headers=admin_headers,
                json={"decision": "approved"},
            )
            assert rider_approved.status_code == 200
            assert rider_approved.json()["status"] == "approved"
            async with factory() as session:
                rider = await session.get(Rider, "owner-2")
                assert rider is not None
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
