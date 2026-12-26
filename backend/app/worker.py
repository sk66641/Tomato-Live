import asyncio

from redis.asyncio import Redis

from app.core.config import settings
from app.db.session import SessionLocal
from app.services.dispatch_worker import worker_loop


async def main() -> None:
    redis = Redis.from_url(
        settings.active_redis_url, decode_responses=True, socket_timeout=10
    )
    try:
        await worker_loop(SessionLocal, redis)
    finally:
        await redis.aclose()


if __name__ == "__main__":
    asyncio.run(main())
