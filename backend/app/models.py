from datetime import date, datetime
from sqlalchemy import Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text, func, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), index=True)
    business_name: Mapped[str] = mapped_column(String(180))
    phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    city: Mapped[str | None] = mapped_column(String(100), nullable=True)
    state: Mapped[str | None] = mapped_column(String(100), nullable=True)
    pin_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class AccountAccessRequest(Base):
    """Pending privileged account onboarding; credentials are stored only as a hash."""
    __tablename__ = "account_access_requests"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role_requested: Mapped[str] = mapped_column(String(20), index=True)
    business_name: Mapped[str] = mapped_column(String(180))
    phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    contract_reference: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class Listing(Base):
    __tablename__ = "listings"
    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    ingredient: Mapped[str] = mapped_column(String(160), index=True)
    stock: Mapped[float] = mapped_column(Float)
    price: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(32))
    moq: Mapped[float] = mapped_column(Float, default=0)
    lead_time_days: Mapped[int] = mapped_column(Integer, default=1)
    delivery_capacity: Mapped[float | None] = mapped_column(Float, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    supplier = relationship("User")
    volume_discount = relationship("ListingVolumeDiscount", back_populates="listing", uselist=False,
                                   cascade="all, delete-orphan")

    @property
    def pool_discount_min_quantity(self) -> float | None:
        return self.volume_discount.min_pooled_quantity if self.volume_discount else None

    @property
    def pool_discount_percent(self) -> float | None:
        return self.volume_discount.discount_percent if self.volume_discount else None


class ListingVolumeDiscount(Base):
    """Supplier-authored discount unlocked by a nearby cooperative pool."""
    __tablename__ = "listing_volume_discounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    listing_id: Mapped[int] = mapped_column(ForeignKey("listings.id", ondelete="CASCADE"), unique=True, index=True)
    min_pooled_quantity: Mapped[float] = mapped_column(Float)
    discount_percent: Mapped[float] = mapped_column(Float)
    listing = relationship("Listing", back_populates="volume_discount")


class Requirement(Base):
    __tablename__ = "requirements"
    id: Mapped[int] = mapped_column(primary_key=True)
    restaurant_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    ingredient: Mapped[str] = mapped_column(String(160), index=True)
    quantity: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(32))
    budget: Mapped[float | None] = mapped_column(Float, nullable=True)
    delivery_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(32), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class SavedRestaurantIngredient(Base):
    """Restaurant ingredient data saved by the manager, separate from procurement requests."""
    __tablename__ = "saved_restaurant_ingredients"
    id: Mapped[int] = mapped_column(primary_key=True)
    restaurant_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    ingredient: Mapped[str] = mapped_column(String(160), index=True)
    quantity: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(32))
    budget: Mapped[float | None] = mapped_column(Float, nullable=True)
    delivery_date: Mapped[date] = mapped_column(Date)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ProcurementOrder(Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(primary_key=True)
    requirement_id: Mapped[int] = mapped_column(ForeignKey("requirements.id"), index=True)
    listing_id: Mapped[int] = mapped_column(ForeignKey("listings.id"))
    restaurant_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    quantity: Mapped[float] = mapped_column(Float)
    unit_price: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(32), default="pending_supplier")
    delivery_status: Mapped[str] = mapped_column(String(32), default="not_started")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    requirement = relationship("Requirement")
    listing = relationship("Listing")
    restaurant = relationship("User", foreign_keys=[restaurant_id])
    supplier = relationship("User", foreign_keys=[supplier_id])


class CooperativePoolDeal(Base):
    """A privacy-scoped cooperative quote and restaurant opt-in snapshot."""
    __tablename__ = "cooperative_pool_deals"
    id: Mapped[int] = mapped_column(primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    source_group_id: Mapped[str] = mapped_column(String(100))
    supplier_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    listing_id: Mapped[int] = mapped_column(ForeignKey("listings.id"))
    ingredient: Mapped[str] = mapped_column(String(160))
    unit: Mapped[str] = mapped_column(String(32))
    delivery_date: Mapped[date] = mapped_column(Date)
    pooled_quantity: Mapped[float] = mapped_column(Float)
    discount_percent: Mapped[float] = mapped_column(Float, default=0)
    unit_price: Mapped[float] = mapped_column(Float)
    participant_ids_json: Mapped[str] = mapped_column(Text)
    accepted_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    requirements_json: Mapped[str] = mapped_column(Text)
    order_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    status: Mapped[str] = mapped_column(String(32), default="awaiting_restaurants")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    supplier = relationship("User")
    listing = relationship("Listing")


class DeliveryVehicle(Base):
    """Supplier-owned delivery capacity used by Model 3 route planning."""
    __tablename__ = "delivery_vehicles"
    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    capacity_weight_kg: Mapped[float] = mapped_column(Float, default=0)
    capacity_volume_liters: Mapped[float] = mapped_column(Float, default=0)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    supplier = relationship("User")


class DeliveryRoutePlan(Base):
    """Private Model 3 route result, scoped to the supplier that generated it."""
    __tablename__ = "delivery_route_plans"
    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    route_date: Mapped[date] = mapped_column(Date, index=True)
    result_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    supplier = relationship("User")


class DeliveryRouteAssignment(Base):
    """A VROOM vehicle and stop assignment for one existing supplier order."""
    __tablename__ = "delivery_route_assignments"
    __table_args__ = (UniqueConstraint("plan_id", "order_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("delivery_route_plans.id"), index=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    vehicle_id: Mapped[int] = mapped_column(ForeignKey("delivery_vehicles.id"), index=True)
    stop_index: Mapped[int] = mapped_column(Integer)
    plan = relationship("DeliveryRoutePlan")
    order = relationship("ProcurementOrder")
    vehicle = relationship("DeliveryVehicle")


class DeliveryPartnerContract(Base):
    __tablename__ = "delivery_partner_contracts"
    id: Mapped[int] = mapped_column(primary_key=True)
    partner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True, index=True)
    contract_reference: Mapped[str] = mapped_column(String(120), unique=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    partner = relationship("User")


class DeliveryShipment(Base):
    __tablename__ = "delivery_shipments"
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), unique=True, index=True)
    partner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    status: Mapped[str] = mapped_column(String(32), default="assigned", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
    order = relationship("ProcurementOrder")
    partner = relationship("User")


class ContractedRoutePlan(Base):
    __tablename__ = "contracted_route_plans"
    id: Mapped[int] = mapped_column(primary_key=True)
    partner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    route_date: Mapped[date] = mapped_column(Date, index=True)
    result_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class ContractedRouteStop(Base):
    __tablename__ = "contracted_route_stops"
    __table_args__ = (UniqueConstraint("plan_id", "shipment_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("contracted_route_plans.id"), index=True)
    shipment_id: Mapped[int] = mapped_column(ForeignKey("delivery_shipments.id"), index=True)
    stop_index: Mapped[int] = mapped_column(Integer)


class SalesObservation(Base):
    """Explicit product sales observations; zero is valid only when explicitly recorded."""
    __tablename__ = "sales_observations"
    __table_args__ = (UniqueConstraint("restaurant_id", "outlet_code", "product_id", "sales_date"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    restaurant_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    outlet_code: Mapped[str] = mapped_column(String(120))
    product_id: Mapped[str] = mapped_column(String(120), index=True)
    sales_date: Mapped[date] = mapped_column(Date, index=True)
    units_sold: Mapped[float] = mapped_column(Float)


class RecipeIngredient(Base):
    __tablename__ = "recipe_ingredients"
    __table_args__ = (UniqueConstraint("restaurant_id", "product_id", "ingredient", "unit"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    restaurant_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    product_id: Mapped[str] = mapped_column(String(120), index=True)
    ingredient: Mapped[str] = mapped_column(String(160), index=True)
    quantity_per_serving: Mapped[float] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(32))
    verified: Mapped[bool] = mapped_column(Boolean, default=False)


class RestaurantInventory(Base):
    __tablename__ = "restaurant_inventory"
    __table_args__ = (UniqueConstraint("restaurant_id", "ingredient", "unit"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    restaurant_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    ingredient: Mapped[str] = mapped_column(String(160), index=True)
    unit: Mapped[str] = mapped_column(String(32))
    current_stock: Mapped[float] = mapped_column(Float)
    reserved_stock: Mapped[float] = mapped_column(Float, default=0)
    safety_stock: Mapped[float] = mapped_column(Float, default=0)


class IngredientCatalog(Base):
    __tablename__ = "ingredient_catalogue"
    id: Mapped[int] = mapped_column(primary_key=True)
    standard_name: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    normalized_name: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    category: Mapped[str] = mapped_column(String(100), default="Other")
    compatible_units: Mapped[str] = mapped_column(Text, default="[]")
    verified: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    suggested_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class IngredientAlias(Base):
    __tablename__ = "ingredient_aliases"
    id: Mapped[int] = mapped_column(primary_key=True)
    ingredient_id: Mapped[int] = mapped_column(ForeignKey("ingredient_catalogue.id"), index=True)
    alias: Mapped[str] = mapped_column(String(160))
    normalized_alias: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    ingredient = relationship("IngredientCatalog")


class IngredientDraft(Base):
    __tablename__ = "ingredient_drafts"
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    role: Mapped[str] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(String(180), default="Untitled list")
    rows_json: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class IngredientImportBatch(Base):
    __tablename__ = "ingredient_import_batches"
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    role: Mapped[str] = mapped_column(String(20))
    filename: Mapped[str] = mapped_column(String(255))
    rows_json: Mapped[str] = mapped_column(Text)
    summary_json: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="preview")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())


class IngredientRecordArchive(Base):
    __tablename__ = "ingredient_record_archive"
    __table_args__ = (UniqueConstraint("owner_id", "role", "record_kind", "record_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    role: Mapped[str] = mapped_column(String(20))
    record_kind: Mapped[str] = mapped_column(String(20))
    record_id: Mapped[int] = mapped_column(Integer)
    archived_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
