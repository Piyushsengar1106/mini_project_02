from datetime import date
from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator
from typing import Literal


class AccountAccessRequestCreate(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)
    role_requested: Literal["admin", "delivery_partner"]
    business_name: str = Field(min_length=2, max_length=180)
    phone: str | None = Field(default=None, max_length=40)


class AccountAccessDecision(BaseModel):
    contract_reference: str | None = Field(default=None, min_length=3, max_length=120)


class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10)
    role: str
    business_name: str = Field(min_length=2, max_length=180)
    phone: str | None = None
    address: str | None = None
    city: str | None = None
    state: str | None = None
    pin_code: str | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)


class UserUpdate(BaseModel):
    business_name: str | None = None
    phone: str | None = None
    address: str | None = None
    city: str | None = None
    state: str | None = None
    pin_code: str | None = None
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)


class UserOut(BaseModel):
    id: int
    email: str
    role: str
    business_name: str
    phone: str | None
    address: str | None
    city: str | None
    state: str | None
    pin_code: str | None
    latitude: float | None
    longitude: float | None
    model_config = ConfigDict(from_attributes=True)


class Login(BaseModel):
    email: EmailStr
    password: str


class ListingCreate(BaseModel):
    ingredient: str = Field(min_length=1, max_length=160)
    stock: float = Field(gt=0)
    price: float = Field(gt=0)
    unit: str = Field(min_length=1, max_length=32)
    moq: float = Field(default=0, ge=0)
    lead_time_days: int = Field(default=1, ge=0)
    delivery_capacity: float | None = Field(default=None, gt=0)
    pool_discount_min_quantity: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    pool_discount_percent: float | None = Field(default=None, gt=0, le=50, allow_inf_nan=False)

    @model_validator(mode="after")
    def discount_fields_are_paired(self):
        if (self.pool_discount_min_quantity is None) != (self.pool_discount_percent is None):
            raise ValueError("Set both the pooled quantity target and discount percentage, or leave both blank")
        return self


class ListingOut(BaseModel):
    id: int
    supplier_id: int
    ingredient: str
    stock: float
    price: float
    unit: str
    moq: float
    lead_time_days: int
    delivery_capacity: float | None
    pool_discount_min_quantity: float | None = None
    pool_discount_percent: float | None = None
    model_config = ConfigDict(from_attributes=True)


class RequirementCreate(BaseModel):
    ingredient: str = Field(min_length=1, max_length=160)
    quantity: float = Field(gt=0)
    unit: str = Field(min_length=1, max_length=32)
    budget: int | None = Field(default=None, gt=0)
    delivery_date: date


class OrderCreate(BaseModel):
    listing_id: int
    quantity: float = Field(gt=0)


class BulkOrderItem(BaseModel):
    requirement_id: int = Field(gt=0)
    listing_id: int = Field(gt=0)


class BulkOrderCreate(BaseModel):
    rows: list[BulkOrderItem] = Field(min_length=1, max_length=100)


class PoolDealJoin(BaseModel):
    group_id: str = Field(min_length=1, max_length=100)
    listing_id: int = Field(gt=0)


class OrderStatusUpdate(BaseModel):
    status: str


class DeliveryVehicleCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    capacity_weight_kg: float = Field(default=0, ge=0, allow_inf_nan=False)
    capacity_volume_liters: float = Field(default=0, ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_capacity(self):
        if self.capacity_weight_kg <= 0 and self.capacity_volume_liters <= 0:
            raise ValueError("At least one vehicle capacity must be greater than zero")
        return self


class DeliveryVehicleOut(BaseModel):
    id: int
    supplier_id: int
    name: str
    capacity_weight_kg: float
    capacity_volume_liters: float
    active: bool
    model_config = ConfigDict(from_attributes=True)


class ContractedPartnerCreate(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10)
    business_name: str = Field(min_length=2, max_length=180)
    phone: str | None = None
    contract_reference: str = Field(min_length=3, max_length=120)


class DeliveryDispatch(BaseModel):
    order_ids: list[int] = Field(min_length=1, max_length=50)
    partner_id: int = Field(gt=0)


class ShipmentStatusUpdate(BaseModel):
    status: str


class SalesObservationCreate(BaseModel):
    outlet_code: str = Field(min_length=1, max_length=120)
    product_id: int = Field(ge=0)
    sales_date: date
    units_sold: float = Field(ge=0, allow_inf_nan=False)


class RecipeIngredientCreate(BaseModel):
    product_id: int = Field(ge=0)
    ingredient: str = Field(min_length=1, max_length=160)
    quantity_per_serving: float = Field(gt=0, allow_inf_nan=False)
    unit: str = Field(min_length=1, max_length=32)
    verified: bool = False


class RestaurantInventoryCreate(BaseModel):
    ingredient: str = Field(min_length=1, max_length=160)
    unit: str = Field(min_length=1, max_length=32)
    current_stock: float = Field(ge=0, allow_inf_nan=False)
    reserved_stock: float = Field(default=0, ge=0, allow_inf_nan=False)
    safety_stock: float = Field(default=0, ge=0, allow_inf_nan=False)


class IngredientBulkRequest(BaseModel):
    rows: list[dict] = Field(min_length=1, max_length=500)


class IngredientDraftCreate(BaseModel):
    title: str = Field(default="Untitled list", min_length=1, max_length=180)
    rows: list[dict] = Field(max_length=500)


class IngredientBulkUpdate(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)
    changes: dict


class IngredientArchiveRequest(BaseModel):
    ids: list[int] = Field(min_length=1, max_length=500)
    action: str = Field(pattern="^(archive|restore|delete)$")


class IngredientCatalogSuggestion(BaseModel):
    standard_name: str = Field(min_length=2, max_length=160)
    category: str = Field(default="Other", min_length=1, max_length=100)
    compatible_units: list[str] = Field(min_length=1, max_length=20)
    aliases: list[str] = Field(default_factory=list, max_length=20)
