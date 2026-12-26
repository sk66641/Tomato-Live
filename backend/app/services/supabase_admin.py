from typing import Literal

import httpx
from fastapi import HTTPException

from app.core.config import settings
from app.core.security import APPLICATION_ROLES


async def grant_workspace_role(
    user_id: str, workspace: Literal["restaurant", "rider"]
) -> None:
    service_key = settings.supabase_service_role_key
    project_url = (settings.supabase_url or "").rstrip("/")
    if not service_key or not project_url:
        raise HTTPException(
            status_code=503,
            detail="Workspace approval requires Supabase admin credentials",
        )

    url = f"{project_url}/auth/v1/admin/users/{user_id}"
    headers = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
    }
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(url, headers=headers)
            if response.status_code == 404:
                raise HTTPException(status_code=404, detail="Supabase user not found")
            if response.is_error:
                raise HTTPException(
                    status_code=502, detail="Unable to retrieve Supabase user"
                )
            response_user = response.json()
            if not isinstance(response_user, dict):
                raise HTTPException(
                    status_code=502, detail="Supabase returned an invalid user response"
                )
            user = response_user.get("user", response_user)
            if not isinstance(user, dict):
                raise HTTPException(
                    status_code=502, detail="Supabase returned an invalid user response"
                )
            app_metadata = user.get("app_metadata")
            if not isinstance(app_metadata, dict):
                app_metadata = {}

            existing_roles = app_metadata.get("tomato_roles")
            if existing_roles is None:
                legacy_role = app_metadata.get("tomato_role")
                existing_roles = [] if legacy_role is None else [legacy_role]
            if not isinstance(existing_roles, list) or any(
                not isinstance(role, str) or role not in APPLICATION_ROLES
                for role in existing_roles
            ):
                raise HTTPException(
                    status_code=409,
                    detail="Existing Supabase workspace roles are invalid",
                )

            roles = set(existing_roles)
            roles.update(("customer", workspace))
            app_metadata["tomato_roles"] = sorted(roles)
            update_response = await client.put(
                url,
                headers=headers,
                json={"app_metadata": app_metadata},
            )
            if update_response.is_error:
                raise HTTPException(
                    status_code=502, detail="Unable to update Supabase workspace roles"
                )
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=503,
            detail="Supabase workspace role service is temporarily unavailable",
        ) from exc
