import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis
from sqlalchemy.exc import SQLAlchemyError

from app.api.routes import (
    auth,
    catalog,
    evaluation,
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
from app.services.location_service import store_location

logger = logging.getLogger(__name__)


async def maintain_evaluation_rider_presence(redis) -> None:
    from app.core.evaluation import EVALUATION_LOCATION, EVALUATION_RIDER_ID

    while True:
        try:
            async with SessionLocal() as db:
                await store_location(
                    redis,
                    db,
                    EVALUATION_RIDER_ID,
                    EVALUATION_LOCATION[0],
                    EVALUATION_LOCATION[1],
                )
        except (SQLAlchemyError, OSError):
            logger.exception("Evaluation rider heartbeat failed; retrying in 5 seconds")
            await asyncio.sleep(5)
        else:
            await asyncio.sleep(30)


@asynccontextmanager
async def lifespan(app: FastAPI):
    redis = Redis.from_url(
        settings.active_redis_url, decode_responses=True, socket_timeout=10
    )
    app.state.redis = redis
    app.state.session_factory = SessionLocal
    worker_task = None
    evaluation_presence_task = None
    if settings.open_evaluation:
        worker_task = asyncio.create_task(worker_loop(SessionLocal, redis))
        evaluation_presence_task = asyncio.create_task(
            maintain_evaluation_rider_presence(redis)
        )
    elif settings.run_embedded_worker:
        worker_task = asyncio.create_task(worker_loop(SessionLocal, redis))
    yield
    if worker_task:
        worker_task.cancel()
        try:
            await worker_task
        except asyncio.CancelledError:
            pass
    if evaluation_presence_task:
        evaluation_presence_task.cancel()
        try:
            await evaluation_presence_task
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
    evaluation.router,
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
