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
    RestaurantCreate,
    RestaurantOut,
    RestaurantProfileUpdate,
    RiderCreate,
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
async def list_restaurants(db: AsyncSession = Depends(get_db)):
    return list(
        await db.scalars(select(Restaurant).order_by(Restaurant.name, Restaurant.id))
    )


@router.get("/restaurants/{restaurant_id}/menu", response_model=list[MenuItemOut])
async def list_menu(
    restaurant_id: str,
    user: UserContext | None = Depends(optional_current_user),
    db: AsyncSession = Depends(get_db),
):
    if await db.get(Restaurant, restaurant_id) is None:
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
