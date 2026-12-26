from datetime import datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import UserContext, current_user, require_roles
from app.db.models import Restaurant, Rider, WorkspaceApplication
from app.db.session import get_db
from app.schemas import (
    RestaurantApplicationCreate,
    RiderApplicationCreate,
    WorkspaceApplicationOut,
    WorkspaceApplicationReview,
)
from app.services.supabase_admin import grant_workspace_role

router = APIRouter(
    prefix="/api/workspace-applications", tags=["workspace applications"]
)
admin_router = APIRouter(
    prefix="/api/admin/workspace-applications", tags=["workspace administration"]
)


async def _submit_application(
    db: AsyncSession,
    user_id: str,
    workspace: Literal["restaurant", "rider"],
    values: dict[str, str | float],
) -> WorkspaceApplication:
    application = await db.scalar(
        select(WorkspaceApplication)
        .where(
            WorkspaceApplication.user_id == user_id,
            WorkspaceApplication.workspace == workspace,
        )
        .with_for_update()
    )
    if application is not None:
        if application.status != "rejected":
            raise HTTPException(
                status_code=409,
                detail=f"A {application.status} {workspace} application already exists",
            )
        for field, value in values.items():
            setattr(application, field, value)
        application.status = "pending"
        application.review_notes = None
        application.reviewed_by = None
        application.reviewed_at = None
    else:
        application = WorkspaceApplication(
            user_id=user_id,
            workspace=workspace,
            status="pending",
            **values,
        )
        db.add(application)
    try:
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=409,
            detail=f"A {workspace} application already exists",
        ) from exc
    await db.refresh(application)
    return application


@router.get("/mine", response_model=list[WorkspaceApplicationOut])
async def list_my_applications(
    user: UserContext = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    if settings.open_evaluation:
        return []
    applications = await db.scalars(
        select(WorkspaceApplication)
        .where(WorkspaceApplication.user_id == user["id"])
        .order_by(WorkspaceApplication.created_at.desc())
    )
    return list(applications)


@router.post(
    "/restaurant",
    response_model=WorkspaceApplicationOut,
    status_code=201,
)
async def apply_for_restaurant(
    payload: RestaurantApplicationCreate,
    user: UserContext = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    if settings.open_evaluation:
        raise HTTPException(
            status_code=404, detail="Workspace applications are disabled in evaluation mode"
        )
    if "restaurant" in user["roles"]:
        raise HTTPException(
            status_code=409, detail="Restaurant access is already approved"
        )
    return await _submit_application(
        db,
        user["id"],
        "restaurant",
        {
            "restaurant_name": payload.restaurant_name,
            "restaurant_lat": payload.lat,
            "restaurant_lng": payload.lng,
        },
    )


@router.post("/rider", response_model=WorkspaceApplicationOut, status_code=201)
async def apply_for_rider(
    payload: RiderApplicationCreate,
    user: UserContext = Depends(current_user),
    db: AsyncSession = Depends(get_db),
):
    if settings.open_evaluation:
        raise HTTPException(
            status_code=404, detail="Workspace applications are disabled in evaluation mode"
        )
    if "rider" in user["roles"]:
        raise HTTPException(
            status_code=409, detail="Delivery partner access is already approved"
        )
    return await _submit_application(
        db,
        user["id"],
        "rider",
        {"vehicle_type": payload.vehicle_type},
    )


@admin_router.get("", response_model=list[WorkspaceApplicationOut])
async def list_applications(
    status: Annotated[
        Literal["pending", "approved", "rejected"] | None, Query()
    ] = None,
    _user: UserContext = Depends(require_roles("admin")),
    db: AsyncSession = Depends(get_db),
):
    if settings.open_evaluation:
        return []
    query = select(WorkspaceApplication)
    if status is not None:
        query = query.where(WorkspaceApplication.status == status)
    applications = await db.scalars(
        query.order_by(WorkspaceApplication.created_at.desc())
    )
    return list(applications)


@admin_router.post(
    "/{application_id}/review",
    response_model=WorkspaceApplicationOut,
)
async def review_application(
    application_id: str,
    payload: WorkspaceApplicationReview,
    user: UserContext = Depends(require_roles("admin")),
    db: AsyncSession = Depends(get_db),
):
    if settings.open_evaluation:
        raise HTTPException(
            status_code=404, detail="Workspace approvals are disabled in evaluation mode"
        )
    application = await db.scalar(
        select(WorkspaceApplication)
        .where(WorkspaceApplication.id == application_id)
        .with_for_update()
    )
    if application is None:
        raise HTTPException(status_code=404, detail="Workspace application not found")
    if application.status != "pending":
        raise HTTPException(
            status_code=409, detail="Only pending applications can be reviewed"
        )

    if payload.decision == "approved":
        if application.workspace == "restaurant":
            if (
                application.restaurant_name is None
                or application.restaurant_lat is None
                or application.restaurant_lng is None
            ):
                raise HTTPException(
                    status_code=409,
                    detail="Restaurant application is missing required details",
                )
            restaurant = await db.get(Restaurant, application.user_id)
            if restaurant is None:
                restaurant = Restaurant(
                    id=application.user_id,
                    name=application.restaurant_name,
                    lat=application.restaurant_lat,
                    lng=application.restaurant_lng,
                )
                db.add(restaurant)
            else:
                restaurant.name = application.restaurant_name
                restaurant.lat = application.restaurant_lat
                restaurant.lng = application.restaurant_lng
        else:
            rider = await db.get(Rider, application.user_id)
            if rider is None:
                db.add(
                    Rider(
                        id=application.user_id,
                        capacity=1,
                        active_order_count=0,
                    )
                )
        await db.commit()
        await grant_workspace_role(application.user_id, application.workspace)
    application.status = payload.decision
    application.review_notes = payload.review_notes
    application.reviewed_by = user["id"]
    application.reviewed_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(application)
    return application
