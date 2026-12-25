from fastapi import APIRouter, Query, Request

from app.services.surge_service import surge_snapshot

router = APIRouter(prefix="/api/zones", tags=["zones"])


@router.get("/surge")
async def get_surge(
    request: Request,
    lat: float = Query(ge=-90, le=90),
    lng: float = Query(ge=-180, le=180),
):
    return await surge_snapshot(request.app.state.redis, lat, lng)
