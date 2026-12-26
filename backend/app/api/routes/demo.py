from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import UserContext, require_roles
from app.db.models import DemoUser
from app.db.session import get_db
from app.schemas import DemoUserOut, DemoUserUpdate

router = APIRouter(
    prefix="/api/admin/demo-users",
    tags=["demo administration"],
)


def _require_demo_mode() -> None:
    if not settings.demo_mode:
        raise HTTPException(status_code=404, detail="Demo administration is disabled")


@router.get("", response_model=list[DemoUserOut])
async def list_demo_users(
    _user: UserContext = Depends(require_roles("admin")),
    db: AsyncSession = Depends(get_db),
):
    _require_demo_mode()
    users = await db.scalars(
        select(DemoUser).order_by(DemoUser.last_seen_at.desc(), DemoUser.id)
    )
    return list(users)


@router.patch("/{demo_user_id}", response_model=DemoUserOut)
async def update_demo_user(
    demo_user_id: str,
    payload: DemoUserUpdate,
    user: UserContext = Depends(require_roles("admin")),
    db: AsyncSession = Depends(get_db),
):
    _require_demo_mode()
    if demo_user_id == user.get("demo_user_key") and not payload.is_active:
        raise HTTPException(
            status_code=409, detail="You cannot disable your own demo account"
        )
    demo_user = await db.get(DemoUser, demo_user_id)
    if demo_user is None:
        raise HTTPException(status_code=404, detail="Demo user not found")
    demo_user.is_active = payload.is_active
    await db.commit()
    await db.refresh(demo_user)
    return demo_user
