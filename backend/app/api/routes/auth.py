from fastapi import APIRouter, Depends

from app.core.security import UserContext, current_user

router = APIRouter(prefix="/api", tags=["authentication"])


@router.get("/me")
async def get_current_user(user: UserContext = Depends(current_user)):
    return {
        key: value
        for key, value in user.items()
        if key != "evaluation_participant_key"
    }
