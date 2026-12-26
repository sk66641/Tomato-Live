import asyncio
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Annotated, NotRequired, TypedDict

import jwt
from fastapi import Depends, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.config import settings

bearer = HTTPBearer(auto_error=False)
APPLICATION_ROLES = {"customer", "restaurant", "rider", "admin"}


class UserContext(TypedDict):
    id: str
    role: str
    roles: list[str]
    evaluation_access: NotRequired[bool]
    evaluation_participant_key: NotRequired[str]
    evaluation_workspace_ids: NotRequired[dict[str, str]]


def _evaluation_user_context(user_id: str, workspace: str | None) -> UserContext:
    from app.core.evaluation import (
        evaluation_participant_key,
        evaluation_workspace_ids_for_user,
    )

    active_role = workspace or "customer"
    if active_role not in APPLICATION_ROLES:
        raise HTTPException(status_code=403, detail="Invalid evaluation workspace")
    workspace_ids = evaluation_workspace_ids_for_user(user_id, settings.jwt_secret)
    return {
        "id": workspace_ids[active_role],
        "role": active_role,
        "roles": sorted(APPLICATION_ROLES),
        "evaluation_access": True,
        "evaluation_participant_key": evaluation_participant_key(
            user_id, settings.jwt_secret
        ),
        "evaluation_workspace_ids": workspace_ids,
    }


def create_access_token(user_id: str, role: str, expires_minutes: int = 60) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "sub": user_id,
            "role": role,
            "iat": now,
            "exp": now + timedelta(minutes=expires_minutes),
        },
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )


async def current_user(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer)
    ],
    workspace: Annotated[str | None, Header(alias="X-Tomato-Workspace")] = None,
) -> UserContext:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    return await decode_access_token_async(credentials.credentials, workspace)


def decode_access_token(
    token: str | None, workspace: str | None = None
) -> UserContext:
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required")

    if settings.supabase_url:
        return _decode_supabase_access_token(token, workspace)

    try:
        claims = jwt.decode(
            token, settings.jwt_secret, algorithms=[settings.jwt_algorithm]
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired token") from exc
    if not isinstance(claims.get("sub"), str):
        raise HTTPException(status_code=401, detail="Invalid token claims")
    if settings.open_evaluation:
        return _evaluation_user_context(claims["sub"], workspace)
    if not isinstance(claims.get("role"), str):
        raise HTTPException(status_code=401, detail="Invalid token claims")
    if claims["role"] not in APPLICATION_ROLES:
        raise HTTPException(status_code=403, detail="Application role not assigned")
    if workspace is not None and workspace != claims["role"]:
        raise HTTPException(status_code=403, detail="Workspace access not approved")
    return {
        "id": claims["sub"],
        "role": claims["role"],
        "roles": [claims["role"]],
    }


async def decode_access_token_async(
    token: str | None, workspace: str | None = None
) -> UserContext:
    user = await asyncio.to_thread(decode_access_token, token, workspace)
    participant_key = user.get("evaluation_participant_key")
    if user.get("evaluation_access") and participant_key:
        from app.services.evaluation_service import ensure_evaluation_participant_active

        await ensure_evaluation_participant_active(participant_key)
    return user


def _decode_supabase_access_token(
    token: str, workspace: str | None = None
) -> UserContext:
    project_url = (settings.supabase_url or "").rstrip("/")
    issuer = f"{project_url}/auth/v1"
    jwks_url = f"{issuer}/.well-known/jwks.json"
    try:
        signing_key = _jwks_client(jwks_url).get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["ES256", "RS256"],
            audience=settings.supabase_jwt_audience,
            issuer=issuer,
            options={"require": ["exp", "sub", "iss", "aud"]},
        )
    except jwt.PyJWKClientConnectionError as exc:
        raise HTTPException(
            status_code=503,
            detail="Authentication verification temporarily unavailable",
        ) from exc
    except jwt.PyJWKClientError as exc:
        raise HTTPException(
            status_code=401,
            detail=(
                "No matching Supabase signing key; verify SUPABASE_URL matches "
                "the token issuer"
            ),
        ) from exc
    except jwt.InvalidIssuerError as exc:
        raise HTTPException(
            status_code=401,
            detail="Supabase token issuer does not match SUPABASE_URL",
        ) from exc
    except jwt.InvalidAudienceError as exc:
        raise HTTPException(
            status_code=401,
            detail="Supabase token audience does not match SUPABASE_JWT_AUDIENCE",
        ) from exc
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=401, detail="Supabase access token expired"
        ) from exc
    except jwt.InvalidSignatureError as exc:
        raise HTTPException(
            status_code=401, detail="Invalid Supabase token signature"
        ) from exc
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired token") from exc

    app_metadata = claims.get("app_metadata")
    if not isinstance(app_metadata, dict):
        app_metadata = {}
    role_claim = app_metadata.get("tomato_roles")
    if isinstance(role_claim, list):
        granted_roles = role_claim
    elif role_claim is None:
        legacy_role = app_metadata.get("tomato_role")
        granted_roles = [] if legacy_role is None else [legacy_role]
    else:
        granted_roles = []
    roles = {"customer"} | {
        role
        for role in granted_roles
        if isinstance(role, str) and role in APPLICATION_ROLES
    }
    user_id = claims.get("sub")
    if not isinstance(user_id, str):
        raise HTTPException(status_code=401, detail="Invalid token claims")
    if settings.open_evaluation:
        return _evaluation_user_context(user_id, workspace)
    preferred_role = app_metadata.get("tomato_role")
    active_role = workspace or (
        preferred_role
        if isinstance(preferred_role, str) and preferred_role in roles
        else "customer"
    )
    if active_role not in roles:
        raise HTTPException(status_code=403, detail="Workspace access not approved")
    return {
        "id": user_id,
        "role": active_role,
        "roles": sorted(roles),
    }


@lru_cache(maxsize=4)
def _jwks_client(jwks_url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(jwks_url, timeout=5)


async def optional_current_user(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer)
    ],
    workspace: Annotated[str | None, Header(alias="X-Tomato-Workspace")] = None,
) -> UserContext | None:
    if credentials is None:
        return None
    return await decode_access_token_async(credentials.credentials, workspace)


def require_roles(*roles: str):
    async def dependency(
        user: Annotated[UserContext, Depends(current_user)],
    ) -> UserContext:
        if user["role"] not in roles:
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        return user

    return dependency
