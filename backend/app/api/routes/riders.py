from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import UserContext, require_roles
from app.db.models import DispatchOffer, Rider
from app.db.session import get_db
from app.schemas import LocationUpdate
from app.services.dispatch_worker import accept_offer
from app.services.location_service import store_location

router = APIRouter(prefix="/api/riders", tags=["riders"])


def _check_rider(user: UserContext, rider_id: str) -> None:
    if user["role"] != "admin" and user["id"] != rider_id:
        raise HTTPException(status_code=403, detail="Rider identity mismatch")


@router.post("/{rider_id}/location", status_code=204)
async def update_location(
    rider_id: str,
    payload: LocationUpdate,
    request: Request,
    user: UserContext = Depends(require_roles("rider", "admin")),
    db: AsyncSession = Depends(get_db),
):
    _check_rider(user, rider_id)
    rider = await db.get(Rider, rider_id)
    if rider is None:
        raise HTTPException(status_code=404, detail="Rider not found")
    if not rider.is_active:
        raise HTTPException(status_code=403, detail="Delivery partner is disabled")
    await store_location(
        request.app.state.redis,
        db,
        rider_id,
        payload.lat,
        payload.lng,
        payload.timestamp,
    )


@router.get("/{rider_id}/offers")
async def list_offers(
    rider_id: str,
    user: UserContext = Depends(require_roles("rider", "admin")),
    db: AsyncSession = Depends(get_db),
):
    _check_rider(user, rider_id)
    rider = await db.get(Rider, rider_id)
    if rider is None:
        raise HTTPException(status_code=404, detail="Rider not found")
    if not rider.is_active:
        raise HTTPException(status_code=403, detail="Delivery partner is disabled")
    now = datetime.now(timezone.utc)
    offers = await db.scalars(
        select(DispatchOffer).where(
            DispatchOffer.rider_id == rider_id,
            DispatchOffer.status == "PENDING",
            DispatchOffer.expires_at > now,
        )
    )
    return {
        "offers": [
            {"offer_id": offer.id, "order_id": offer.order_id}
            for offer in offers
        ]
    }


@router.post("/{rider_id}/offers/{offer_id}/accept")
async def accept_rider_offer(
    rider_id: str,
    offer_id: str,
    request: Request,
    user: UserContext = Depends(require_roles("rider", "admin")),
):
    _check_rider(user, rider_id)
    return await accept_offer(
        request.app.state.session_factory, request.app.state.redis, rider_id, offer_id
    )
