from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from app.db.models import DemoUser
from app.db.session import SessionLocal


async def ensure_demo_user_active(user_key: str) -> None:
    async with SessionLocal() as db:
        demo_user = await db.get(DemoUser, user_key)
        if demo_user is None:
            demo_user = DemoUser(
                id=user_key,
                display_name=f"Demo participant {user_key[:8]}",
                is_active=True,
            )
            db.add(demo_user)
            try:
                await db.commit()
            except IntegrityError:
                await db.rollback()
                demo_user = await db.get(DemoUser, user_key)
                if demo_user is None:
                    raise
        if not demo_user.is_active:
            raise HTTPException(
                status_code=403,
                detail="Demo account access is disabled by an administrator",
            )

        now = datetime.now(timezone.utc)
        last_seen = demo_user.last_seen_at
        if last_seen.tzinfo is None:
            last_seen = last_seen.replace(tzinfo=timezone.utc)
        if (now - last_seen).total_seconds() >= 60:
            demo_user.last_seen_at = now
            await db.commit()
