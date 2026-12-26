import asyncio
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.config import settings

bearer = HTTPBearer(auto_error=False)
APPLICATION_ROLES = {"customer", "restaurant", "rider", "admin"}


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
) -> dict[str, str]:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    return await decode_access_token_async(credentials.credentials)


def decode_access_token(token: str | None) -> dict[str, str]:
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required")

    if settings.supabase_url:
        return _decode_supabase_access_token(token)

    try:
        claims = jwt.decode(
            token, settings.jwt_secret, algorithms=[settings.jwt_algorithm]
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired token") from exc
    if not isinstance(claims.get("sub"), str) or not isinstance(
        claims.get("role"), str
    ):
        raise HTTPException(status_code=401, detail="Invalid token claims")
    if claims["role"] not in APPLICATION_ROLES:
        raise HTTPException(status_code=403, detail="Application role not assigned")
    return {"id": claims["sub"], "role": claims["role"]}


async def decode_access_token_async(token: str | None) -> dict[str, str]:
    return await asyncio.to_thread(decode_access_token, token)


def _decode_supabase_access_token(token: str) -> dict[str, str]:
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
    role = app_metadata.get("tomato_role") if isinstance(app_metadata, dict) else None
    user_id = claims.get("sub")
    if not isinstance(user_id, str):
        raise HTTPException(status_code=401, detail="Invalid token claims")
    if role is None:
        role = "customer"
    if not isinstance(role, str) or role not in APPLICATION_ROLES:
        raise HTTPException(status_code=403, detail="Application role not assigned")
    return {"id": user_id, "role": role}


@lru_cache(maxsize=4)
def _jwks_client(jwks_url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(jwks_url, timeout=5)


async def optional_current_user(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer)
    ],
) -> dict[str, str] | None:
    if credentials is None:
        return None
    return await decode_access_token_async(credentials.credentials)


def require_roles(*roles: str):
    async def dependency(
        user: Annotated[dict[str, str], Depends(current_user)],
    ) -> dict[str, str]:
        if user["role"] not in roles:
            raise HTTPException(status_code=403, detail="Insufficient permissions")
        return user

    return dependency
