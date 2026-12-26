import asyncio

from app.core.config import settings
from app.services import supabase_admin


def test_workspace_role_grant_merges_existing_app_metadata(monkeypatch):
    received = {}
    original_metadata = {
        "provider": "email",
        "tomato_role": "customer",
        "tomato_roles": ["customer"],
    }

    class FakeResponse:
        status_code = 200
        is_error = False

        def json(self):
            return {"user": {"app_metadata": original_metadata.copy()}}

    class FakeClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, url, headers):
            received["url"] = url
            received["headers"] = headers
            return FakeResponse()

        async def put(self, url, headers, json):
            received["updated_metadata"] = json["app_metadata"]
            return FakeResponse()

    monkeypatch.setattr(settings, "supabase_url", "https://project.supabase.co")
    monkeypatch.setattr(settings, "supabase_service_role_key", "server-only-key")
    monkeypatch.setattr(supabase_admin.httpx, "AsyncClient", FakeClient)

    asyncio.run(supabase_admin.grant_workspace_role("user-1", "rider"))

    assert received["url"] == "https://project.supabase.co/auth/v1/admin/users/user-1"
    assert received["headers"]["apikey"] == "server-only-key"
    assert received["updated_metadata"] == {
        "provider": "email",
        "tomato_role": "customer",
        "tomato_roles": ["customer", "rider"],
    }
