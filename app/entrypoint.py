import os

import uvicorn
from alembic import command
from alembic.config import Config

from app.core.config import settings


def main() -> None:
    command.upgrade(Config("alembic.ini"), "head")
    uvicorn.run(
        "app.main:app",
        host=settings.api_host,
        port=int(os.getenv("PORT", settings.api_port)),
    )


if __name__ == "__main__":
    main()
