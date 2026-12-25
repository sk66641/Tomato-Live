import time
from uuid import uuid4

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import settings


class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if (
            request.url.path in {"/", "/health"}
            or not settings.rate_limit_enabled
            or (
                settings.rate_limit_eval_bypass
                and (
                    request.url.path.startswith("/api/eval/")
                    or (
                        settings.enable_eval_hooks
                        and request.headers.get("X-Eval-Load-Test") == "true"
                    )
                )
            )
        ):
            return await call_next(request)
        redis = getattr(request.app.state, "redis", None)
        if redis is None:
            return await call_next(request)
        path = request.url.path
        window = settings.rate_limit_window_seconds
        limits = (
            ("/api/orders", settings.rate_limit_orders),
            ("/api/payments/webhook", settings.rate_limit_webhook),
            ("/api/riders", settings.rate_limit_riders),
        )
        maximum = next(
            (limit for prefix, limit in limits if path.startswith(prefix)),
            settings.rate_limit_default,
        )
        now = time.time()
        key = f"ratelimit:{request.client.host if request.client else 'unknown'}:{path}"
        async with redis.pipeline(transaction=True) as pipe:
            await pipe.zremrangebyscore(key, 0, now - window)
            await pipe.zadd(key, {f"{now}:{uuid4()}": now})
            await pipe.zcard(key)
            await pipe.expire(key, window)
            results = await pipe.execute()
        if results[2] > maximum:
            return JSONResponse(
                status_code=429,
                content={
                    "error": {
                        "code": "RATE_LIMITED",
                        "message": "Rate limit exceeded",
                        "details": None,
                    }
                },
            )
        return await call_next(request)
