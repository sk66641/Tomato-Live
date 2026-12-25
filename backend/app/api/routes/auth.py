from fastapi import APIRouter, Depends

from app.core.security import current_user

router = APIRouter(prefix="/api", tags=["authentication"])


@router.get("/me")
async def get_current_user(user: dict[str, str] = Depends(current_user)):
    return user
