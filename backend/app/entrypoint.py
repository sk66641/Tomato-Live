import asyncio
import os

import uvicorn
from alembic import command
from alembic.config import Config

from app.core.config import settings
from app.db.session import engine
from app.seed_evaluation import seed_evaluation_data


async def seed_evaluation_data_and_dispose_engine() -> None:
    try:
        await seed_evaluation_data()
    finally:
        await engine.dispose()


def initialize_database() -> None:
    command.upgrade(Config("alembic.ini"), "head")
    if settings.open_evaluation:
        asyncio.run(seed_evaluation_data_and_dispose_engine())


def main() -> None:
    initialize_database()
    uvicorn.run(
        "app.main:app",
        host=settings.api_host,
        port=int(os.getenv("PORT", settings.api_port)),
    )


if __name__ == "__main__":
    main()
