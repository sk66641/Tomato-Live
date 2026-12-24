from datetime import datetime
from decimal import Decimal
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class OrderItemCreate(BaseModel):
    menu_item_id: str
    quantity: int = Field(ge=1, le=50)


class OrderCreate(BaseModel):
    restaurant_id: str
    total: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    items: list[OrderItemCreate] = Field(default_factory=list, max_length=100)
    pickup_lat: float = Field(ge=-90, le=90)
    pickup_lng: float = Field(ge=-180, le=180)
    dropoff_lat: float = Field(ge=-90, le=90)
    dropoff_lng: float = Field(ge=-180, le=180)


class OrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    status: str
    total: float
    customer_id: str
    restaurant_id: str
    rider_id: str | None
    payment_status: str
    eta_seconds: int | None
    surge_multiplier: float
    created_at: datetime
    updated_at: datetime
    delay_reason: str | None = None


class RestaurantOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    lat: float
    lng: float


class RestaurantCreate(BaseModel):
    id: str = Field(min_length=1, max_length=36)
    name: str = Field(min_length=1, max_length=200)
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


class RiderCreate(BaseModel):
    id: str = Field(min_length=1, max_length=36)
    capacity: int = Field(default=1, ge=1, le=10)


class MenuItemCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    price: Decimal = Field(gt=0, max_digits=12, decimal_places=2)


class MenuItemUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    price: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    is_available: bool | None = None

    @model_validator(mode="after")
    def reject_null_non_nullable_fields(self) -> Self:
        for field in ("name", "price", "is_available"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class MenuItemOut(BaseModel):
    id: str
    restaurant_id: str
    name: str
    description: str | None
    price: float
    is_available: bool


class RazorpayOrderRequest(BaseModel):
    order_id: str


class StatusUpdate(BaseModel):
    status: str


class LocationUpdate(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    timestamp: datetime | None = None


class SupportAsk(BaseModel):
    order_id: str
    question: str


class ActorsRequest(BaseModel):
    riders: int = Field(ge=0, le=500)
    restaurants: int = Field(ge=0, le=200)
    customers: int = Field(ge=0, le=1000)
    near: dict[str, float]
    rider_capacity: int = Field(default=2, ge=1, le=10)


class PaymentWebhook(BaseModel):
    id: str
    type: str
    data: dict
