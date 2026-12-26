from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import (
    UserContext,
    current_user,
    optional_current_user,
    require_roles,
)
from app.db.models import MenuItem, Restaurant, Rider
from app.db.session import get_db
from app.schemas import (
    MenuItemCreate,
    MenuItemOut,
    MenuItemUpdate,
    RestaurantAdminUpdate,
    RestaurantCreate,
    RestaurantOut,
    RestaurantProfileUpdate,
    RiderCreate,
    RiderOut,
    RiderUpdate,
)

router = APIRouter(tags=["catalog"])
admin_router = APIRouter(prefix="/api/admin", tags=["administration"])


def _menu_item_out(item: MenuItem) -> MenuItemOut:
    return MenuItemOut(
        id=item.id,
        restaurant_id=item.restaurant_id,
        name=item.name,
        description=item.description,
        price=float(item.price),
        is_available=item.is_available,
    )


@router.get("/restaurants", response_model=list[RestaurantOut])
async def list_restaurants(
    user: UserContext | None = Depends(optional_current_user),
    db: AsyncSession = Depends(get_db),
):
    query = select(Restaurant)
    if user is None or user["role"] in {"customer", "rider"}:
        query = query.where(Restaurant.is_active.is_(True))
    elif user["role"] == "restaurant":
        query = query.where(
            (Restaurant.is_active.is_(True)) | (Restaurant.id == user["id"])
        )
    return list(await db.scalars(query.order_by(Restaurant.name, Restaurant.id)))


@router.get("/restaurants/{restaurant_id}/menu", response_model=list[MenuItemOut])
async def list_menu(
    restaurant_id: str,
    user: UserContext | None = Depends(optional_current_user),
    db: AsyncSession = Depends(get_db),
):
    restaurant = await db.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    if not restaurant.is_active and not (
        user
        and (
            user["role"] == "admin"
            or (user["role"] == "restaurant" and user["id"] == restaurant_id)
        )
    ):
        raise HTTPException(status_code=404, detail="Restaurant not found")
    query = select(MenuItem).where(MenuItem.restaurant_id == restaurant_id)
    if not (user and user["role"] == "restaurant" and user["id"] == restaurant_id):
        query = query.where(MenuItem.is_available.is_(True))
    items = await db.scalars(query.order_by(MenuItem.name, MenuItem.id))
    return [_menu_item_out(item) for item in items]


@router.patch("/restaurants/{restaurant_id}", response_model=RestaurantOut)
async def update_restaurant_profile(
    restaurant_id: str,
    payload: RestaurantProfileUpdate,
    user: UserContext = Depends(require_roles("restaurant")),
    db: AsyncSession = Depends(get_db),
):
    if restaurant_id != user["id"]:
        raise HTTPException(status_code=403, detail="Restaurant identity mismatch")
    restaurant = await db.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(restaurant, field, value)
    await db.commit()
    await db.refresh(restaurant)
    return restaurant


@router.post(
    "/restaurants/{restaurant_id}/menu",
    response_model=MenuItemOut,
    status_code=201,
)
async def create_restaurant_menu_item(
    restaurant_id: str,
    payload: MenuItemCreate,
    user: UserContext = Depends(require_roles("restaurant")),
    db: AsyncSession = Depends(get_db),
):
    if restaurant_id != user["id"]:
        raise HTTPException(status_code=403, detail="Restaurant identity mismatch")
    if await db.get(Restaurant, restaurant_id) is None:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    item = MenuItem(restaurant_id=restaurant_id, **payload.model_dump())
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return _menu_item_out(item)


@router.patch(
    "/restaurants/{restaurant_id}/menu/{item_id}",
    response_model=MenuItemOut,
)
async def update_restaurant_menu_item(
    restaurant_id: str,
    item_id: str,
    payload: MenuItemUpdate,
    user: UserContext = Depends(require_roles("restaurant")),
    db: AsyncSession = Depends(get_db),
):
    if restaurant_id != user["id"]:
        raise HTTPException(status_code=403, detail="Restaurant identity mismatch")
    item = await db.get(MenuItem, item_id)
    if item is None or item.restaurant_id != restaurant_id:
        raise HTTPException(status_code=404, detail="Menu item not found")
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=422, detail="At least one field is required")
    for field, value in changes.items():
        setattr(item, field, value)
    await db.commit()
    await db.refresh(item)
    return _menu_item_out(item)


@router.delete(
    "/restaurants/{restaurant_id}/menu/{item_id}",
    status_code=204,
)
async def delete_restaurant_menu_item(
    restaurant_id: str,
    item_id: str,
    user: UserContext = Depends(require_roles("restaurant")),
    db: AsyncSession = Depends(get_db),
):
    if restaurant_id != user["id"]:
        raise HTTPException(status_code=403, detail="Restaurant identity mismatch")
    item = await db.get(MenuItem, item_id)
    if item is None or item.restaurant_id != restaurant_id:
        raise HTTPException(status_code=404, detail="Menu item not found")
    await db.delete(item)
    await db.commit()


@admin_router.get(
    "/restaurants/{restaurant_id}/menu",
    response_model=list[MenuItemOut],
)
async def list_all_menu_items(
    restaurant_id: str,
    _user: UserContext = Depends(require_roles("admin")),
    db: AsyncSession = Depends(get_db),
):
    if await db.get(Restaurant, restaurant_id) is None:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    items = await db.scalars(
        select(MenuItem)
        .where(MenuItem.restaurant_id == restaurant_id)
        .order_by(MenuItem.name, MenuItem.id)
    )
    return [_menu_item_out(item) for item in items]


@admin_router.post("/restaurants", response_model=RestaurantOut, status_code=201)
async def create_restaurant(
    payload: RestaurantCreate,
    _user: UserContext = Depends(require_roles("admin")),
    db: AsyncSession = Depends(get_db),
):
    if await db.get(Restaurant, payload.id) is not None:
        raise HTTPException(status_code=409, detail="Restaurant already exists")
    restaurant = Restaurant(**payload.model_dump())
    db.add(restaurant)
    await db.commit()
    await db.refresh(restaurant)
    return restaurant


@admin_router.patch("/restaurants/{restaurant_id}", response_model=RestaurantOut)
async def update_admin_restaurant(
    restaurant_id: str,
    payload: RestaurantAdminUpdate,
    _user: UserContext = Depends(require_roles("admin")),
    db: AsyncSession = Depends(get_db),
):
    restaurant = await db.get(Restaurant, restaurant_id)
    if restaurant is None:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(restaurant, field, value)
    await db.commit()
    await db.refresh(restaurant)
    return restaurant


@admin_router.post(
    "/restaurants/{restaurant_id}/menu",
    response_model=MenuItemOut,
    status_code=201,
)
async def create_menu_item(
    restaurant_id: str,
    payload: MenuItemCreate,
    _user: UserContext = Depends(require_roles("admin")),
    db: AsyncSession = Depends(get_db),
):
    if await db.get(Restaurant, restaurant_id) is None:
        raise HTTPException(status_code=404, detail="Restaurant not found")
    item = MenuItem(restaurant_id=restaurant_id, **payload.model_dump())
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return _menu_item_out(item)


@admin_router.patch("/menu/{item_id}", response_model=MenuItemOut)
async def update_menu_item(
    item_id: str,
    payload: MenuItemUpdate,
    _user: UserContext = Depends(require_roles("admin")),
    db: AsyncSession = Depends(get_db),
):
    item = await db.get(MenuItem, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Menu item not found")
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=422, detail="At least one field is required")
    for field, value in changes.items():
        setattr(item, field, value)
    await db.commit()
    await db.refresh(item)
    return _menu_item_out(item)


@admin_router.delete("/menu/{item_id}", status_code=204)
async def delete_menu_item(
    item_id: str,
    _user: UserContext = Depends(require_roles("admin")),
    db: AsyncSession = Depends(get_db),
):
    item = await db.get(MenuItem, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Menu item not found")
    await db.delete(item)
    await db.commit()


@admin_router.get("/riders", response_model=list[RiderOut])
async def list_riders(
    _user: UserContext = Depends(require_roles("admin")),
    db: AsyncSession = Depends(get_db),
):
    riders = await db.scalars(select(Rider).order_by(Rider.id))
    return list(riders)


@admin_router.post("/riders", status_code=201)
async def create_rider(
    payload: RiderCreate,
    _user: UserContext = Depends(require_roles("admin")),
    db: AsyncSession = Depends(get_db),
):
    if await db.get(Rider, payload.id) is not None:
        raise HTTPException(status_code=409, detail="Rider already exists")
    rider = Rider(
        id=payload.id,
        capacity=payload.capacity,
        active_order_count=0,
    )
    db.add(rider)
    await db.commit()
    return {"id": rider.id, "capacity": rider.capacity}


@admin_router.patch("/riders/{rider_id}", response_model=RiderOut)
async def update_rider(
    rider_id: str,
    payload: RiderUpdate,
    _user: UserContext = Depends(require_roles("admin")),
    db: AsyncSession = Depends(get_db),
):
    rider = await db.scalar(
        select(Rider).where(Rider.id == rider_id).with_for_update()
    )
    if rider is None:
        raise HTTPException(status_code=404, detail="Rider not found")
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("is_active") is False and rider.active_order_count > 0:
        raise HTTPException(
            status_code=409, detail="Cannot disable a delivery partner with active orders"
        )
    if changes.get("capacity", rider.capacity) < rider.active_order_count:
        raise HTTPException(
            status_code=409, detail="Capacity cannot be below active deliveries"
        )
    for field, value in changes.items():
        setattr(rider, field, value)
    await db.commit()
    await db.refresh(rider)
    return rider
