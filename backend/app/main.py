import asyncio
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis

from app.api.routes import (
    auth,
    catalog,
    eval,
    orders,
    payments,
    riders,
    support,
    workspaces,
    zones,
)
from app.core.config import settings
from app.core.errors import (
    http_error_handler,
    unhandled_error_handler,
    validation_error_handler,
)
from app.core.rate_limit import RateLimitMiddleware
from app.db.models import Base
from app.db.session import SessionLocal, engine
from app.services.dispatch_worker import worker_loop


@asynccontextmanager
async def lifespan(app: FastAPI):
    redis = Redis.from_url(
        settings.redis_url, decode_responses=True, socket_timeout=10
    )
    app.state.redis = redis
    app.state.session_factory = SessionLocal
    worker_task = None
    if settings.run_embedded_worker:
        worker_task = asyncio.create_task(worker_loop(SessionLocal, redis))
    yield
    if worker_task:
        worker_task.cancel()
        try:
            await worker_task
        except asyncio.CancelledError:
            pass
    await redis.aclose()
    await engine.dispose()


app = FastAPI(
    title="Tomato Live",
    version="0.1.0",
    lifespan=lifespan,
    docs_url=None if settings.app_env == "production" else "/docs",
    redoc_url=None if settings.app_env == "production" else "/redoc",
    openapi_url=None if settings.app_env == "production" else "/openapi.json",
)
app.add_middleware(RateLimitMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip()
        for origin in settings.cors_origins.split(",")
        if origin.strip()
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_exception_handler(401, http_error_handler)
app.add_exception_handler(403, http_error_handler)
app.add_exception_handler(404, http_error_handler)
app.add_exception_handler(409, http_error_handler)
app.add_exception_handler(422, http_error_handler)
app.add_exception_handler(429, http_error_handler)
app.add_exception_handler(Exception, unhandled_error_handler)
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

app.add_exception_handler(StarletteHTTPException, http_error_handler)
app.add_exception_handler(RequestValidationError, validation_error_handler)
for route in (
    auth.router,
    catalog.router,
    catalog.admin_router,
    workspaces.router,
    workspaces.admin_router,
    orders.router,
    riders.router,
    payments.router,
    support.router,
    eval.router,
    zones.router,
):
    app.include_router(route)


@app.get("/")
async def root():
    return {"service": "Tomato Live API", "status": "ok"}


@app.get("/health")
async def health():
    return {"status": "ok"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=settings.api_host,
        port=int(os.getenv("PORT", settings.api_port)),
    )
