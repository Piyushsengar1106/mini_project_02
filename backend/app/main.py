from datetime import date, datetime
from contextlib import asynccontextmanager
import csv
import io
import json
import logging
import hashlib
import math
from pathlib import Path
import re
import zipfile
from typing import Any
from fastapi import Depends, FastAPI, HTTPException, UploadFile, File, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from openpyxl import Workbook, load_workbook
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app.config import settings
from app.database import Base, engine, get_db
from app.models import (Listing, ProcurementOrder, Requirement, User, AccountAccessRequest, SalesObservation,
                        RecipeIngredient, RestaurantInventory, IngredientCatalog,
                        IngredientAlias, IngredientDraft, IngredientImportBatch,
                        IngredientRecordArchive, SavedRestaurantIngredient,
                        DeliveryVehicle, DeliveryRoutePlan, DeliveryRouteAssignment,
                        ListingVolumeDiscount, CooperativePoolDeal, DeliveryPartnerContract,
                        DeliveryShipment, ContractedRoutePlan, ContractedRouteStop)
from app.schemas import (ListingCreate, ListingOut, Login, OrderCreate, OrderStatusUpdate,
                         RequirementCreate, UserCreate, UserOut, UserUpdate,
                         SalesObservationCreate, RecipeIngredientCreate, RestaurantInventoryCreate,
                         IngredientBulkRequest, IngredientDraftCreate, IngredientBulkUpdate,
                         IngredientArchiveRequest, IngredientCatalogSuggestion,
                         DeliveryVehicleCreate, DeliveryVehicleOut,
                         BulkOrderCreate, PoolDealJoin, ContractedPartnerCreate,
                         DeliveryDispatch, ShipmentStatusUpdate, AccountAccessRequestCreate,
                         AccountAccessDecision)
from app.security import create_access_token, decode_token, hash_password, verify_password
from app.services.ai.model_registry import registry
from app.services.ai.forecasting.service import ForecastInput
from app.services.ai.ingredient_forecast import convert_quantity, recursive_product_forecast
from app.services.ai.routing.service import order_delivery_amount, vehicle_capacity
from app.services.ingredient_manager import (canonical_key, catalogue_index, find_duplicate,
                                               normalize_name, validate_row)

Base.metadata.create_all(bind=engine)
logger = logging.getLogger("cpsid.api")


def seed_ingredient_catalogue() -> None:
    """Add a small curated master vocabulary without creating account records."""
    curated = [
        ("Tomato", "Vegetables", ["kg", "g"], ["Tomatoes", "Tamatar"]),
        ("Onion", "Vegetables", ["kg", "g"], ["Onions", "Pyaaz"]),
        ("Potato", "Vegetables", ["kg", "g"], ["Potatoes", "Aloo"]),
        ("Rice", "Grains", ["kg", "g"], ["Chawal"]),
        ("Wheat flour", "Grains", ["kg", "g"], ["Atta"]),
        ("Milk", "Dairy", ["L", "ml"], ["Doodh"]),
        ("Paneer", "Dairy", ["kg", "g"], []),
        ("Cooking oil", "Oils", ["L", "ml"], ["Oil"]),
        ("Salt", "Seasonings", ["kg", "g"], []),
        ("Sugar", "Sweeteners", ["kg", "g"], ["Shakkar"]),
    ]
    db = next(get_db())
    try:
        for name, category, units, aliases in curated:
            normalized = normalize_name(name)
            item = db.query(IngredientCatalog).filter_by(normalized_name=normalized).first()
            if item is None:
                item = IngredientCatalog(standard_name=name, normalized_name=normalized, category=category,
                                         compatible_units=json.dumps(units), verified=True)
                db.add(item); db.flush()
            for alias in aliases:
                alias_key = normalize_name(alias)
                if not db.query(IngredientAlias).filter_by(normalized_alias=alias_key).first():
                    db.add(IngredientAlias(ingredient_id=item.id, alias=alias, normalized_alias=alias_key, verified=True))
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Ingredient catalogue seed failed")
    finally:
        db.close()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Load registered models independently; a failed model check does not prevent the API starting.
    seed_ingredient_catalogue()
    result = registry.reload("demand_forecasting")
    if not result or result[0]["status"] != "Available":
        logger.error("Model 1 startup load did not succeed: %s", result)
    pooling_result = registry.reload("order_pooling")
    if not pooling_result or pooling_result[0]["status"] != "Available":
        logger.error("Model 2 startup load did not succeed: %s", pooling_result)
    routing_result = registry.reload("route_optimization")
    if not routing_result or routing_result[0]["status"] != "Available":
        logger.error("Model 3 startup load did not succeed: %s", routing_result)
    yield


app = FastAPI(title="CPSID Procurement Platform", version="1.0.0", description="Restaurant and supplier procurement with modular AI integration.", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=settings.allowed_origins, allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
bearer = HTTPBearer(auto_error=False)


def current_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db)) -> User:
    if not credentials:
        raise HTTPException(status_code=401, detail="Authentication required")
    try:
        claims = decode_token(credentials.credentials)
        user = db.get(User, int(claims["sub"]))
    except (ValueError, KeyError, TypeError):
        user = None
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid or expired authentication token")
    return user


def require_role(*roles: str):
    def dependency(user: User = Depends(current_user)):
        if user.role not in roles:
            raise HTTPException(status_code=403, detail="This action is not available for your account role")
        return user
    return dependency


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "cpsid-api"}


@app.post("/api/auth/register", response_model=UserOut, status_code=201)
def register(payload: UserCreate, db: Session = Depends(get_db)):
    if payload.role not in {"restaurant", "supplier"}:
        raise HTTPException(422, "role must be restaurant or supplier")
    if db.scalar(select(User).where(User.email == payload.email.lower())):
        raise HTTPException(409, "An account with this email already exists")
    user_data = payload.model_dump(exclude={"password"})
    user_data["email"] = payload.email.lower()
    user_data["password_hash"] = hash_password(payload.password)
    user = User(**user_data)
    db.add(user); db.commit(); db.refresh(user)
    return user


@app.post("/api/auth/login")
def login(payload: Login, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == payload.email.lower()))
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(401, "Email or password is incorrect")
    return {"access_token": create_access_token(user.id, user.role), "token_type": "bearer", "user": UserOut.model_validate(user)}


@app.post("/api/auth/access-requests", status_code=202)
def submit_account_access_request(payload: AccountAccessRequestCreate, db: Session = Depends(get_db)):
    """Request a privileged account. No user account or login is created before admin approval."""
    email = payload.email.lower()
    business_name = payload.business_name.strip()
    if len(business_name) < 2:
        raise HTTPException(422, "Business name must contain at least two non-space characters")
    if db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(409, "An account with this email already exists")
    if db.scalar(select(AccountAccessRequest.id).where(
        AccountAccessRequest.email == email, AccountAccessRequest.status == "pending")):
        raise HTTPException(409, "An access request for this email is already pending")
    request = AccountAccessRequest(email=email, password_hash=hash_password(payload.password),
        role_requested=payload.role_requested, business_name=business_name,
        phone=payload.phone, status="pending")
    db.add(request)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A matching access request could not be submitted")
    db.refresh(request)
    return {"id": request.id, "email": request.email, "role_requested": request.role_requested,
            "status": request.status, "message": "Request submitted. An administrator must approve it before sign-in is available."}


@app.get("/api/admin/access-requests")
def list_account_access_requests(user: User = Depends(require_role("admin")), db: Session = Depends(get_db)):
    requests = db.scalars(select(AccountAccessRequest).order_by(AccountAccessRequest.created_at.desc(),
                                  AccountAccessRequest.id.desc()).limit(200))
    return [{"id": row.id, "email": row.email, "role_requested": row.role_requested,
             "business_name": row.business_name, "phone": row.phone, "status": row.status,
             "contract_reference": row.contract_reference, "created_at": row.created_at}
            for row in requests]


@app.post("/api/admin/access-requests/{request_id}/approve")
def approve_account_access_request(request_id: int, payload: AccountAccessDecision,
        user: User = Depends(require_role("admin")), db: Session = Depends(get_db)):
    request = db.scalar(select(AccountAccessRequest).where(AccountAccessRequest.id == request_id).with_for_update())
    if request is None:
        raise HTTPException(404, "Access request not found")
    if request.status != "pending":
        raise HTTPException(409, "This access request has already been reviewed")
    if db.scalar(select(User.id).where(User.email == request.email)):
        raise HTTPException(409, "An account with this email already exists")
    contract_reference = (payload.contract_reference or "").strip()
    if request.role_requested == "delivery_partner":
        if len(contract_reference) < 3:
            raise HTTPException(422, "Contract reference is required to approve a delivery company")
        if db.scalar(select(DeliveryPartnerContract.id).where(
                DeliveryPartnerContract.contract_reference == contract_reference)):
            raise HTTPException(409, "Contract reference already exists")
    elif payload.contract_reference:
        raise HTTPException(422, "Contract reference is only used for delivery companies")
    account = User(email=request.email, password_hash=request.password_hash,
                   role=request.role_requested, business_name=request.business_name, phone=request.phone)
    try:
        db.add(account); db.flush()
        if request.role_requested == "delivery_partner":
            db.add(DeliveryPartnerContract(partner_id=account.id, contract_reference=contract_reference))
        request.status = "approved"
        request.contract_reference = contract_reference or None
        request.reviewed_at = datetime.utcnow()
        request.reviewed_by = user.id
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Account or contract details conflict with an existing record")
    return {"id": account.id, "email": account.email, "business_name": account.business_name,
            "role": account.role, "status": "approved", "contract_reference": contract_reference or None}


@app.post("/api/admin/access-requests/{request_id}/reject")
def reject_account_access_request(request_id: int, user: User = Depends(require_role("admin")),
                                  db: Session = Depends(get_db)):
    request = db.scalar(select(AccountAccessRequest).where(AccountAccessRequest.id == request_id).with_for_update())
    if request is None:
        raise HTTPException(404, "Access request not found")
    if request.status != "pending":
        raise HTTPException(409, "This access request has already been reviewed")
    request.status = "rejected"
    request.password_hash = ""
    request.reviewed_at = datetime.utcnow()
    request.reviewed_by = user.id
    db.commit()
    return {"id": request.id, "status": request.status}


@app.get("/api/me", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return user


@app.patch("/api/me", response_model=UserOut)
def update_profile(payload: UserUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(user, key, value)
    db.commit(); db.refresh(user)
    return user


def _save_listing_discount(db: Session, listing: Listing, min_quantity: float | None,
                           percent: float | None) -> None:
    tier = listing.volume_discount
    if min_quantity is None:
        if tier is not None:
            db.delete(tier)
            listing.volume_discount = None
        return
    if tier is None:
        tier = ListingVolumeDiscount(listing_id=listing.id, min_pooled_quantity=min_quantity,
                                     discount_percent=percent)
        db.add(tier)
    else:
        tier.min_pooled_quantity = min_quantity
        tier.discount_percent = percent


@app.get("/api/listings", response_model=list[ListingOut])
def list_listings(ingredient: str | None = None, db: Session = Depends(get_db), user: User = Depends(current_user)):
    query = select(Listing).where(Listing.active.is_(True))
    if user.role == "supplier":
        query = query.where(Listing.supplier_id == user.id)
    if ingredient:
        query = query.where(Listing.ingredient.ilike(ingredient.strip()))
    return list(db.scalars(query.order_by(Listing.ingredient, Listing.price)))


@app.post("/api/listings", response_model=ListingOut, status_code=201)
def create_listing(payload: ListingCreate, user: User = Depends(require_role("supplier")), db: Session = Depends(get_db)):
    values = payload.model_dump()
    discount_min = values.pop("pool_discount_min_quantity")
    discount_percent = values.pop("pool_discount_percent")
    listing = Listing(**values, supplier_id=user.id)
    db.add(listing); db.flush()
    _save_listing_discount(db, listing, discount_min, discount_percent)
    db.commit(); db.refresh(listing)
    return listing


@app.patch("/api/listings/{listing_id}", response_model=ListingOut)
def update_listing(listing_id: int, payload: ListingCreate, user: User = Depends(require_role("supplier")), db: Session = Depends(get_db)):
    listing = db.get(Listing, listing_id)
    if not listing or listing.supplier_id != user.id:
        raise HTTPException(404, "Listing not found")
    values = payload.model_dump()
    discount_min = values.pop("pool_discount_min_quantity")
    discount_percent = values.pop("pool_discount_percent")
    for key, value in values.items(): setattr(listing, key, value)
    _save_listing_discount(db, listing, discount_min, discount_percent)
    db.commit(); db.refresh(listing)
    return listing


@app.delete("/api/listings/{listing_id}", status_code=204)
def delete_listing(listing_id: int, user: User = Depends(require_role("supplier")), db: Session = Depends(get_db)):
    listing = db.get(Listing, listing_id)
    if not listing or listing.supplier_id != user.id: raise HTTPException(404, "Listing not found")
    listing.active = False; db.commit()


@app.post("/api/requirements", status_code=201)
def create_requirement(payload: RequirementCreate, user: User = Depends(require_role("restaurant")), db: Session = Depends(get_db)):
    if payload.delivery_date < date.today(): raise HTTPException(422, "Delivery date must be today or later")
    item = Requirement(**payload.model_dump(), restaurant_id=user.id)
    db.add(item); db.commit(); db.refresh(item)
    return item


@app.post("/api/requirements/bulk")
def create_requirements_bulk(payload: IngredientBulkRequest, user: User = Depends(require_role("restaurant")),
                             db: Session = Depends(get_db)):
    if len(payload.model_dump_json().encode("utf-8")) > 2 * 1024 * 1024:
        raise HTTPException(413, "Bulk requests are limited to 2 MB")
    standards, aliases = catalogue_index(db)
    seen: set[tuple] = set()
    results, created = [], []
    for row_number, raw in enumerate(payload.rows, 1):
        cleaned, errors = validate_row(raw, "restaurant", standards, aliases)
        if errors:
            results.append({"row": row_number, "status": "invalid", "errors": errors})
            continue
        key = (canonical_key(cleaned["ingredient"], standards, aliases), cleaned["unit"].casefold(),
               cleaned["delivery_date"])
        duplicate_query = select(Requirement).where(Requirement.restaurant_id == user.id,
            func.lower(Requirement.unit) == cleaned["unit"].casefold(), Requirement.delivery_date == cleaned["delivery_date"])
        prior = next((r for r in db.scalars(duplicate_query) if canonical_key(r.ingredient, standards, aliases) == key[0]), None)
        if key in seen or prior:
            results.append({"row": row_number, "status": "duplicate", "errors": ["An identical requirement already exists; no record was created."]})
            continue
        seen.add(key)
        row = Requirement(**cleaned, restaurant_id=user.id)
        db.add(row); created.append((row_number, row))
    try:
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.exception("Bulk requirements transaction failed", extra={"account_id": user.id})
        raise HTTPException(500, "Bulk requirement submission failed; no rows were published.") from exc
    for row_number, row in created:
        db.refresh(row)
        results.append({"row": row_number, "status": "created", "id": row.id})
    results.sort(key=lambda item: item["row"])
    return {"total": len(results), "created": len(created), "invalid": sum(r["status"] == "invalid" for r in results),
            "duplicates": sum(r["status"] == "duplicate" for r in results), "results": results}


def owned_requirement(requirement_id: int, restaurant_id: int, db: Session, *, lock: bool = False) -> Requirement:
    query = select(Requirement).where(Requirement.id == requirement_id, Requirement.restaurant_id == restaurant_id)
    if lock:
        query = query.with_for_update()
    item = db.scalar(query)
    archived = db.scalar(select(IngredientRecordArchive.id).where(
        IngredientRecordArchive.owner_id == restaurant_id, IngredientRecordArchive.record_kind == "requirement",
        IngredientRecordArchive.record_id == requirement_id))
    if not item or item.restaurant_id != restaurant_id or archived: raise HTTPException(404, "Requirement not found")
    return item


@app.get("/api/requirements")
def list_requirements(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role == "restaurant":
        archived_ids = select(IngredientRecordArchive.record_id).where(
            IngredientRecordArchive.owner_id == user.id, IngredientRecordArchive.record_kind == "requirement")
        return list(db.scalars(select(Requirement).where(Requirement.restaurant_id == user.id,
            Requirement.id.not_in(archived_ids)).order_by(Requirement.created_at.desc())))
    # Supplier requests are visible only when the supplier has a feasible compatible listing.
    listings = list(db.scalars(select(Listing).where(Listing.supplier_id == user.id, Listing.active.is_(True))))
    archived_ids = select(IngredientRecordArchive.record_id).where(IngredientRecordArchive.record_kind == "requirement")
    requests = list(db.scalars(select(Requirement).where(Requirement.status == "open",
        Requirement.id.not_in(archived_ids)).order_by(Requirement.delivery_date)))
    today = date.today()
    return [r for r in requests if any(
        listing.ingredient.casefold() == r.ingredient.casefold()
        and listing.unit.casefold() == r.unit.casefold()
        and listing.stock >= r.quantity
        and listing.moq <= r.quantity
        and (listing.delivery_capacity is None or listing.delivery_capacity >= r.quantity)
        and listing.lead_time_days <= (r.delivery_date - today).days
        and (r.budget is None or listing.price * r.quantity <= r.budget)
        for listing in listings
    )]


@app.get("/api/requirements/previous")
def previous_requirement_lists(user: User = Depends(require_role("restaurant")), db: Session = Depends(get_db)):
    rows = list(db.scalars(select(Requirement).where(Requirement.restaurant_id == user.id)
                           .order_by(Requirement.created_at.desc()).limit(500)))
    grouped: dict[str, list[dict]] = {}
    for row in rows:
        day = row.created_at.date().isoformat() if row.created_at else "Previous requirements"
        grouped.setdefault(day, []).append({"id": row.id, "ingredient": row.ingredient, "quantity": row.quantity,
            "unit": row.unit, "budget": row.budget, "delivery_date": row.delivery_date.isoformat()})
    return [{"title": f"Requirements from {day}", "date": day, "rows": items} for day, items in grouped.items()]


@app.get("/api/requirements/{requirement_id}/offers")
def offers(requirement_id: int, user: User = Depends(require_role("restaurant")), db: Session = Depends(get_db)):
    req = owned_requirement(requirement_id, user.id, db)
    listings = db.scalars(select(Listing).where(Listing.active.is_(True), Listing.ingredient.ilike(req.ingredient.strip()), Listing.unit.ilike(req.unit.strip()), Listing.stock >= req.quantity, Listing.moq <= req.quantity).join(User, Listing.supplier_id == User.id)).all()
    result = []
    for item in listings:
        if item.lead_time_days > (req.delivery_date - date.today()).days: continue
        if item.delivery_capacity is not None and item.delivery_capacity < req.quantity: continue
        total = item.price * req.quantity
        if req.budget is not None and total > req.budget: continue
        result.append({"listing_id": item.id, "supplier_id": item.supplier_id, "supplier": item.supplier.business_name, "city": item.supplier.city, "ingredient": item.ingredient, "quantity": req.quantity, "stock": item.stock, "moq": item.moq, "delivery_capacity": item.delivery_capacity, "unit": item.unit, "unit_price": item.price, "total_price": round(total, 2), "lead_time_days": item.lead_time_days, "delivery_feasible": True, "ranking": "lowest total price, then shortest lead time"})
    return sorted(result, key=lambda x: (x["total_price"], x["lead_time_days"], x["supplier"].casefold()))


@app.post("/api/requirements/{requirement_id}/orders", status_code=201)
def initiate_order(requirement_id: int, payload: OrderCreate, user: User = Depends(require_role("restaurant")), db: Session = Depends(get_db)):
    req = owned_requirement(requirement_id, user.id, db, lock=True)
    if req.status != "open": raise HTTPException(409, "This requirement is no longer open")
    listing = db.get(Listing, payload.listing_id)
    _validate_order_match(req, listing, payload.quantity)
    order = ProcurementOrder(requirement_id=req.id, listing_id=listing.id, restaurant_id=user.id, supplier_id=listing.supplier_id, quantity=payload.quantity, unit_price=listing.price)
    req.status = "procurement_pending"
    db.add(order); db.commit(); db.refresh(order)
    return order_view(order)


def _validate_order_match(req: Requirement, listing: Listing | None, quantity: float) -> None:
    if not listing or not listing.active: raise HTTPException(404, "Supplier listing not found")
    if listing.ingredient.casefold() != req.ingredient.casefold() or listing.unit.casefold() != req.unit.casefold():
        raise HTTPException(422, "Ingredient and unit must match exactly")
    if quantity != req.quantity: raise HTTPException(422, "Order quantity must match the requirement quantity")
    if listing.stock < quantity or listing.moq > quantity: raise HTTPException(409, "Supplier stock or minimum order quantity is not sufficient")
    if listing.delivery_capacity is not None and listing.delivery_capacity < quantity: raise HTTPException(409, "Supplier delivery capacity is insufficient")
    if listing.lead_time_days > (req.delivery_date - date.today()).days: raise HTTPException(409, "Supplier cannot meet the requested delivery date")
    if req.budget is not None and listing.price * quantity > req.budget: raise HTTPException(409, "Offer exceeds the requirement budget")


@app.post("/api/orders/bulk")
def create_orders_bulk(payload: BulkOrderCreate, user: User = Depends(require_role("restaurant")), db: Session = Depends(get_db)):
    """Create one supplier order per selected requirement atomically."""
    if len(payload.model_dump_json().encode("utf-8")) > 256 * 1024:
        raise HTTPException(413, "Bulk order requests are limited to 256 KB")
    results: list[dict] = []
    validated: list[tuple[int, Requirement, Listing]] = []
    seen_requirements: set[int] = set()
    listing_totals: dict[int, float] = {}
    for row_number, row in enumerate(payload.rows, 1):
        try:
            if row.requirement_id in seen_requirements:
                raise HTTPException(409, "A requirement can appear only once in an order submission")
            seen_requirements.add(row.requirement_id)
            req = owned_requirement(row.requirement_id, user.id, db, lock=True)
            if req.status != "open": raise HTTPException(409, "This requirement is no longer open")
            listing = db.scalar(select(Listing).where(Listing.id == row.listing_id).with_for_update())
            _validate_order_match(req, listing, req.quantity)
            listing_totals[listing.id] = listing_totals.get(listing.id, 0) + req.quantity
            validated.append((row_number, req, listing))
            results.append({"row": row_number, "status": "valid", "requirement_id": req.id})
        except HTTPException as exc:
            results.append({"row": row_number, "status": "invalid", "requirement_id": row.requirement_id,
                            "errors": [exc.detail if isinstance(exc.detail, str) else "Order could not be validated"]})

    for listing_id, total_quantity in listing_totals.items():
        listing = next((item for _, _, item in validated if item.id == listing_id), None)
        if listing and total_quantity > listing.stock:
            for result in results:
                if result.get("status") == "valid" and any(item[0] == result["row"] and item[2].id == listing_id for item in validated):
                    result["status"] = "invalid"
                    result["errors"] = ["Selected orders together exceed this supplier listing's available stock"]
    if any(result["status"] != "valid" for result in results):
        db.rollback()
        return {"submitted": False, "created": 0, "results": results}

    orders = []
    try:
        for _, req, listing in validated:
            order = ProcurementOrder(requirement_id=req.id, listing_id=listing.id, restaurant_id=user.id,
                supplier_id=listing.supplier_id, quantity=req.quantity, unit_price=listing.price)
            req.status = "procurement_pending"
            db.add(order); orders.append(order)
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.exception("Bulk order transaction failed", extra={"restaurant_id": user.id})
        raise HTTPException(500, "Bulk order submission failed; no orders were created") from exc
    for order in orders: db.refresh(order)
    return {"submitted": True, "created": len(orders), "orders": [order_view(order) for order in orders],
            "results": [{"row": index, "status": "created", "order_id": order.id} for index, order in enumerate(orders, 1)]}


def order_view(order: ProcurementOrder):
    return {"id": order.id, "requirement_id": order.requirement_id, "ingredient": order.requirement.ingredient, "restaurant_id": order.restaurant_id, "restaurant": order.restaurant.business_name, "supplier_id": order.supplier_id, "supplier": order.supplier.business_name, "quantity": order.quantity, "unit": order.requirement.unit, "unit_price": order.unit_price, "total_price": round(order.quantity * order.unit_price, 2), "status": order.status, "delivery_status": order.delivery_status, "created_at": order.created_at}


@app.get("/api/orders")
def list_orders(user: User = Depends(current_user), db: Session = Depends(get_db)):
    column = ProcurementOrder.restaurant_id if user.role == "restaurant" else ProcurementOrder.supplier_id
    orders = list(db.scalars(select(ProcurementOrder).where(column == user.id).order_by(ProcurementOrder.created_at.desc())))
    pooled_by_order = {}
    for deal in db.scalars(select(CooperativePoolDeal).where(
            CooperativePoolDeal.status.in_({"sent_to_supplier", "accepted"}))):
        for pooled_order_id in json.loads(deal.order_ids_json or "[]"):
            pooled_by_order[pooled_order_id] = deal.id
    return [{**order_view(order), "cooperative_deal_id": pooled_by_order.get(order.id)} for order in orders]


@app.patch("/api/orders/{order_id}/status")
def update_order_status(order_id: int, payload: OrderStatusUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role not in {"restaurant", "supplier"}:
        raise HTTPException(403, "This action is not available for your account role")
    order_query = select(ProcurementOrder).where(ProcurementOrder.id == order_id)
    if user.role == "supplier":
        order_query = order_query.where(ProcurementOrder.supplier_id == user.id)
    else:
        order_query = order_query.where(ProcurementOrder.restaurant_id == user.id)
    order = db.scalar(order_query.with_for_update())
    if not order or (user.role == "supplier" and order.supplier_id != user.id) or (user.role == "restaurant" and order.restaurant_id != user.id): raise HTTPException(404, "Order not found")
    for pending_deal in db.scalars(select(CooperativePoolDeal).where(
            CooperativePoolDeal.status.in_({"sent_to_supplier", "accepted"})).with_for_update()):
        if order_id in json.loads(pending_deal.order_ids_json or "[]"):
            if pending_deal.status == "sent_to_supplier":
                raise HTTPException(409, "This is a cooperative order. The supplier must accept or reject the full pool together.")
            if payload.status == "cancelled":
                raise HTTPException(409, "This is a cooperative order. Cancel the full pool before delivery starts.")
    allowed = {"supplier": {"accepted", "rejected", "preparing", "dispatched", "delivered"}, "restaurant": {"cancelled"}}
    if payload.status not in allowed[user.role]: raise HTTPException(422, "Invalid status for your account role")
    transitions = {"pending_supplier": {"accepted", "rejected", "cancelled"}, "accepted": {"preparing", "cancelled"}, "preparing": {"dispatched"}, "dispatched": {"delivered"}}
    if payload.status not in transitions.get(order.status, set()): raise HTTPException(409, f"Cannot change order status from {order.status} to {payload.status}")
    prior_status = order.status
    if payload.status == "accepted":
        if order.listing.delivery_capacity is not None and order.listing.delivery_capacity < order.quantity:
            raise HTTPException(409, "Supplier delivery capacity changed; this order cannot be accepted")
        reserved = db.execute(update(Listing).where(
            Listing.id == order.listing_id, Listing.active.is_(True), Listing.stock >= order.quantity,
            Listing.moq <= order.quantity,
            or_(Listing.delivery_capacity.is_(None), Listing.delivery_capacity >= order.quantity),
        ).values(stock=Listing.stock - order.quantity))
        if reserved.rowcount != 1:
            db.rollback()
            raise HTTPException(409, "Listing stock or availability changed; this order cannot be accepted")
    order.status = payload.status
    if payload.status in {"preparing", "dispatched", "delivered"}: order.delivery_status = payload.status
    if payload.status in {"rejected", "cancelled"}: order.requirement.status = "open"
    if payload.status == "delivered": order.requirement.status = "fulfilled"
    if payload.status == "cancelled" and prior_status == "accepted":
        db.execute(update(Listing).where(Listing.id == order.listing_id)
                   .values(stock=Listing.stock + order.quantity))
    db.commit(); db.refresh(order)
    return order_view(order)


@app.get("/api/delivery/vehicles", response_model=list[DeliveryVehicleOut])
def list_delivery_vehicles(user: User = Depends(require_role("supplier")), db: Session = Depends(get_db)):
    return list(db.scalars(select(DeliveryVehicle).where(DeliveryVehicle.supplier_id == user.id)
                           .order_by(DeliveryVehicle.active.desc(), DeliveryVehicle.id)))


@app.post("/api/delivery/vehicles", response_model=DeliveryVehicleOut, status_code=201)
def create_delivery_vehicle(payload: DeliveryVehicleCreate, user: User = Depends(require_role("supplier")),
                            db: Session = Depends(get_db)):
    active_count = db.scalar(select(func.count(DeliveryVehicle.id)).where(
        DeliveryVehicle.supplier_id == user.id, DeliveryVehicle.active.is_(True))) or 0
    # The hosted VROOM service currently allows up to three vehicles per optimization.
    if active_count >= 3:
        raise HTTPException(422, "A supplier can configure up to three active vehicles for route optimization")
    row = DeliveryVehicle(supplier_id=user.id, **payload.model_dump())
    db.add(row); db.commit(); db.refresh(row)
    return row


@app.put("/api/delivery/vehicles/{vehicle_id}", response_model=DeliveryVehicleOut)
def update_delivery_vehicle(vehicle_id: int, payload: DeliveryVehicleCreate,
                            user: User = Depends(require_role("supplier")), db: Session = Depends(get_db)):
    row = db.scalar(select(DeliveryVehicle).where(DeliveryVehicle.id == vehicle_id,
        DeliveryVehicle.supplier_id == user.id, DeliveryVehicle.active.is_(True)))
    if not row: raise HTTPException(404, "Delivery vehicle not found")
    for key, value in payload.model_dump().items(): setattr(row, key, value)
    db.commit(); db.refresh(row)
    return row


@app.delete("/api/delivery/vehicles/{vehicle_id}", status_code=204)
def deactivate_delivery_vehicle(vehicle_id: int, user: User = Depends(require_role("supplier")), db: Session = Depends(get_db)):
    row = db.scalar(select(DeliveryVehicle).where(DeliveryVehicle.id == vehicle_id,
        DeliveryVehicle.supplier_id == user.id, DeliveryVehicle.active.is_(True)))
    if not row: raise HTTPException(404, "Delivery vehicle not found")
    # Keep vehicle rows referenced by prior route assignments for audit/history.
    row.active = False; db.commit()


def _route_order_summary(order: ProcurementOrder, requirement: Requirement, restaurant: User, reason: str) -> dict:
    return {"order_id": order.id, "restaurant_id": restaurant.id, "restaurant": restaurant.business_name,
            "ingredient": requirement.ingredient, "quantity": order.quantity, "unit": requirement.unit,
            "delivery_date": requirement.delivery_date.isoformat(), "reason": reason}


@app.post("/api/ai/route-optimization")
def optimize_supplier_routes(user: User = Depends(require_role("supplier")), db: Session = Depends(get_db)):
    """Assign this supplier's accepted deliveries to owned vehicles and optimize each delivery day."""
    if user.latitude is None or user.longitude is None:
        raise HTTPException(422, "Set the supplier location in Business profile before optimizing delivery routes")
    if not (-90 <= user.latitude <= 90 and -180 <= user.longitude <= 180):
        raise HTTPException(422, "Supplier profile coordinates are invalid")

    vehicles = list(db.scalars(select(DeliveryVehicle).where(
        DeliveryVehicle.supplier_id == user.id, DeliveryVehicle.active.is_(True)).order_by(DeliveryVehicle.id)))
    if not vehicles:
        raise HTTPException(409, "Add at least one active delivery vehicle before optimizing routes")
    if len(vehicles) > 3:
        raise HTTPException(422, "The configured OpenRouteService plan supports up to three vehicles per optimization")

    rows = db.execute(select(ProcurementOrder, Requirement, User)
        .join(Requirement, ProcurementOrder.requirement_id == Requirement.id)
        .join(User, ProcurementOrder.restaurant_id == User.id)
        .where(ProcurementOrder.supplier_id == user.id, ProcurementOrder.status == "accepted")
        .order_by(Requirement.delivery_date, ProcurementOrder.id)).all()
    if not rows:
        return {"model": "VROOM + OpenRouteService", "assigned_count": 0, "eligible_count": 0,
                "routes": [], "unassigned": [], "message": "No accepted orders are ready for route planning."}

    vehicles_by_id = {vehicle.id: vehicle for vehicle in vehicles}
    vroom_vehicles = [{"id": vehicle.id, "description": vehicle.name, "profile": "driving-car",
        "start": [user.longitude, user.latitude], "end": [user.longitude, user.latitude],
        "capacity": vehicle_capacity(vehicle)} for vehicle in vehicles]
    by_date: dict[date, list[dict]] = {}
    unassigned: list[dict] = []
    for order, requirement, restaurant in rows:
        summary = lambda why: _route_order_summary(order, requirement, restaurant, why)
        if restaurant.latitude is None or restaurant.longitude is None:
            unassigned.append(summary("Restaurant location is not set")); continue
        if not (-90 <= restaurant.latitude <= 90 and -180 <= restaurant.longitude <= 180):
            unassigned.append(summary("Restaurant profile coordinates are invalid")); continue
        amount = order_delivery_amount(order.quantity, requirement.unit)
        if amount is None:
            unassigned.append(summary("Unit is not a supported mass (kg/g/mg/tonne) or volume (L/ml) unit")); continue
        if not any(amount[0] <= capacity[0] and amount[1] <= capacity[1]
                   for capacity in (vehicle_capacity(vehicle) for vehicle in vehicles)):
            unassigned.append(summary("Order exceeds every active vehicle's configured capacity")); continue
        by_date.setdefault(requirement.delivery_date, []).append({
            "id": order.id, "description": requirement.ingredient,
            "location": [restaurant.longitude, restaurant.latitude], "delivery": amount, "order": order,
            "requirement": requirement, "restaurant": restaurant,
        })

    eligible_count = sum(len(items) for items in by_date.values())
    if eligible_count > 50:
        raise HTTPException(413, "Route planning is limited to 50 eligible accepted orders per request")

    plans: list[dict] = []
    pending_assignments: list[tuple[int, int, int, int]] = []
    for route_date, jobs in by_date.items():
        request = {
            "vehicles": vroom_vehicles,
            "jobs": [{"id": job["id"], "description": job["description"], "location": job["location"],
                      "delivery": job["delivery"], "service": 120} for job in jobs],
        }
        try:
            result = registry.predict("route_optimization", request)
        except (KeyError, ValueError) as exc:
            raise HTTPException(422, "Route optimization input could not be validated") from exc
        except RuntimeError as exc:
            raise HTTPException(503, str(exc)) from exc

        jobs_by_id = {job["id"]: job for job in jobs}
        optimized_routes = []
        for route in result.get("routes", []):
            vehicle = vehicles_by_id.get(route.get("vehicle"))
            if vehicle is None:
                raise HTTPException(502, "VROOM returned an unknown vehicle assignment")
            stops = []
            for step in route.get("steps", []):
                if step.get("type") != "job" or step.get("id") not in jobs_by_id:
                    continue
                job = jobs_by_id[step["id"]]
                stop_index = len(stops) + 1
                order, requirement, restaurant = job["order"], job["requirement"], job["restaurant"]
                stop = {"order_id": order.id, "restaurant_id": restaurant.id,
                    "restaurant": restaurant.business_name, "latitude": restaurant.latitude,
                    "longitude": restaurant.longitude, "ingredient": requirement.ingredient,
                    "quantity": order.quantity, "unit": requirement.unit,
                    "delivery_date": route_date.isoformat(), "stop_order": stop_index,
                    "arrival_seconds": step.get("arrival"), "load": step.get("load")}
                stops.append(stop)
                pending_assignments.append((order.id, vehicle.id, stop_index, route_date.toordinal()))
            optimized_routes.append({"vehicle_id": vehicle.id, "vehicle_name": vehicle.name,
                "route_date": route_date.isoformat(), "stops": stops,
                "geometry": route.get("geometry"),
                "start_location": [user.latitude, user.longitude],
                "distance_km": round(route["distance"] / 1000, 2) if isinstance(route.get("distance"), (int, float)) else None,
                "travel_minutes": round(route["duration"] / 60, 1) if isinstance(route.get("duration"), (int, float)) else None,
                "delivery_load": route.get("delivery")})

        for item in result.get("unassigned", []):
            job = jobs_by_id.get(item.get("id"))
            if job:
                unassigned.append(_route_order_summary(job["order"], job["requirement"], job["restaurant"],
                    item.get("reason") or "VROOM could not assign this stop to an active vehicle"))
        plans.append({"route_date": route_date.isoformat(), "routes": optimized_routes,
            "unassigned": [entry for entry in unassigned if entry["delivery_date"] == route_date.isoformat()]})

    if not plans:
        return {"model": "VROOM + OpenRouteService", "assigned_count": 0, "eligible_count": eligible_count,
                "routes": [], "unassigned": unassigned, "message": "No accepted orders use supported units and locations."}

    persisted_plans: list[tuple[dict, DeliveryRoutePlan]] = []
    try:
        for plan_data in plans:
            plan = DeliveryRoutePlan(supplier_id=user.id, route_date=date.fromisoformat(plan_data["route_date"]),
                                     result_json=json.dumps(plan_data))
            db.add(plan); db.flush()
            persisted_plans.append((plan_data, plan))
            for assignment_order_id, vehicle_id, stop_index, ordinal in pending_assignments:
                if ordinal == plan.route_date.toordinal():
                    db.add(DeliveryRouteAssignment(plan_id=plan.id, order_id=assignment_order_id,
                        vehicle_id=vehicle_id, stop_index=stop_index))
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.exception("Model 3 route assignment transaction failed", extra={"supplier_id": user.id})
        raise HTTPException(500, "Route assignments could not be saved") from exc
    for plan_data, plan in persisted_plans:
        plan_data["plan_id"] = plan.id
    routes = [route for plan in plans for route in plan["routes"]]
    assigned_count = sum(len(route["stops"]) for route in routes)
    return {"model": "VROOM + OpenRouteService", "assigned_count": assigned_count,
            "eligible_count": eligible_count, "routes": routes, "plans": plans, "unassigned": unassigned}


@app.get("/api/ai/route-optimization/history")
def route_optimization_history(user: User = Depends(require_role("supplier")), db: Session = Depends(get_db)):
    plans = db.scalars(select(DeliveryRoutePlan).where(DeliveryRoutePlan.supplier_id == user.id)
                       .order_by(DeliveryRoutePlan.created_at.desc(), DeliveryRoutePlan.id.desc()).limit(20))
    return [{"plan_id": plan.id, "route_date": plan.route_date.isoformat(), "created_at": plan.created_at,
             **json.loads(plan.result_json)} for plan in plans]


@app.post("/api/admin/delivery-partners", status_code=201)
def create_contracted_delivery_partner(payload: ContractedPartnerCreate,
                                       user: User = Depends(require_role("admin")), db: Session = Depends(get_db)):
    email = payload.email.lower()
    if db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(409, "An account with this email already exists")
    if db.scalar(select(DeliveryPartnerContract.id).where(DeliveryPartnerContract.contract_reference == payload.contract_reference)):
        raise HTTPException(409, "Contract reference already exists")
    partner = User(email=email, password_hash=hash_password(payload.password), role="delivery_partner",
                   business_name=payload.business_name, phone=payload.phone)
    db.add(partner); db.flush()
    db.add(DeliveryPartnerContract(partner_id=partner.id, contract_reference=payload.contract_reference))
    db.commit(); db.refresh(partner)
    return {"id": partner.id, "email": partner.email, "business_name": partner.business_name,
            "contract_reference": payload.contract_reference, "active": True}


@app.get("/api/admin/delivery-partners")
def list_contracted_delivery_partners(user: User = Depends(require_role("admin")), db: Session = Depends(get_db)):
    rows = db.execute(select(DeliveryPartnerContract, User).join(User, User.id == DeliveryPartnerContract.partner_id)
                      .order_by(DeliveryPartnerContract.created_at.desc())).all()
    return [{"id": partner.id, "business_name": partner.business_name, "email": partner.email,
             "contract_reference": contract.contract_reference, "active": contract.active}
            for contract, partner in rows]


@app.get("/api/admin/dispatchable-orders")
def list_dispatchable_orders(user: User = Depends(require_role("admin")), db: Session = Depends(get_db)):
    rows = db.execute(select(ProcurementOrder, Requirement, User)
        .join(Requirement, Requirement.id == ProcurementOrder.requirement_id)
        .join(User, User.id == ProcurementOrder.restaurant_id)
        .where(ProcurementOrder.status.in_({"accepted", "preparing", "dispatched"}))
        .order_by(Requirement.delivery_date, ProcurementOrder.id)).all()
    assigned = set(db.scalars(select(DeliveryShipment.order_id)))
    return [{"order_id": order.id, "ingredient": requirement.ingredient, "quantity": order.quantity,
             "unit": requirement.unit, "delivery_date": requirement.delivery_date.isoformat(),
             "restaurant": restaurant.business_name, "status": order.status, "assigned": order.id in assigned}
            for order, requirement, restaurant in rows]


@app.post("/api/admin/deliveries/dispatch")
def dispatch_confirmed_orders(payload: DeliveryDispatch, user: User = Depends(require_role("admin")),
                              db: Session = Depends(get_db)):
    contract = db.scalar(select(DeliveryPartnerContract).where(
        DeliveryPartnerContract.partner_id == payload.partner_id, DeliveryPartnerContract.active.is_(True)))
    if not contract:
        raise HTTPException(404, "Active contracted delivery partner not found")
    orders = list(db.scalars(select(ProcurementOrder).where(ProcurementOrder.id.in_(payload.order_ids)).with_for_update()))
    if len(orders) != len(set(payload.order_ids)):
        raise HTTPException(404, "One or more orders were not found")
    if any(order.status not in {"accepted", "preparing", "dispatched"} for order in orders):
        raise HTTPException(409, "Only supplier-confirmed orders can be dispatched")
    existing_rows = list(db.scalars(select(DeliveryShipment).where(DeliveryShipment.order_id.in_(payload.order_ids))))
    conflicts = [row.order_id for row in existing_rows if row.partner_id != payload.partner_id]
    if conflicts:
        raise HTTPException(409, "One or more orders are already assigned to another delivery company")
    existing = {row.order_id for row in existing_rows}
    for order in orders:
        if order.id not in existing:
            db.add(DeliveryShipment(order_id=order.id, partner_id=payload.partner_id))
    db.commit()
    return {"partner_id": payload.partner_id, "assigned": len(orders), "message": "Confirmed deliveries dispatched to contracted partner."}


@app.get("/api/deliveries/assigned")
def partner_assigned_deliveries(user: User = Depends(require_role("delivery_partner")), db: Session = Depends(get_db)):
    contract = db.scalar(select(DeliveryPartnerContract).where(
        DeliveryPartnerContract.partner_id == user.id, DeliveryPartnerContract.active.is_(True)))
    if not contract:
        raise HTTPException(403, "Delivery contract is inactive")
    RestaurantUser = aliased(User); SupplierUser = aliased(User)
    shipments = db.execute(select(DeliveryShipment, ProcurementOrder, Requirement, RestaurantUser, SupplierUser)
        .join(ProcurementOrder, ProcurementOrder.id == DeliveryShipment.order_id)
        .join(Requirement, Requirement.id == ProcurementOrder.requirement_id)
        .join(RestaurantUser, RestaurantUser.id == ProcurementOrder.restaurant_id)
        .join(SupplierUser, SupplierUser.id == ProcurementOrder.supplier_id)
        .where(DeliveryShipment.partner_id == user.id,
               DeliveryShipment.status.in_({"assigned", "picked_up", "in_transit"}))
        .order_by(Requirement.delivery_date, DeliveryShipment.id)).all()
    result = []
    for shipment, order, requirement, restaurant, supplier in shipments:
        route_stop = db.scalar(select(ContractedRouteStop).where(ContractedRouteStop.shipment_id == shipment.id)
                               .order_by(ContractedRouteStop.id.desc()))
        route = None
        if route_stop:
            plan = db.get(ContractedRoutePlan, route_stop.plan_id)
            if plan:
                plan_data = json.loads(plan.result_json)
                route = plan_data
        result.append({"shipment_id": shipment.id, "order_id": order.id, "status": shipment.status,
            "ingredient": requirement.ingredient, "quantity": order.quantity, "unit": requirement.unit,
            "delivery_date": requirement.delivery_date.isoformat(), "restaurant": restaurant.business_name,
            "restaurant_address": restaurant.address, "restaurant_latitude": restaurant.latitude,
            "restaurant_longitude": restaurant.longitude, "supplier": supplier.business_name,
            "pickup_address": supplier.address, "pickup_latitude": supplier.latitude,
            "pickup_longitude": supplier.longitude, "route": route})
    return result


@app.post("/api/deliveries/optimize")
def optimize_contracted_partner_routes(user: User = Depends(require_role("delivery_partner")), db: Session = Depends(get_db)):
    """Optimize a contracted partner's assigned deliveries; operational capacity is owned by the partner."""
    contract = db.scalar(select(DeliveryPartnerContract).where(
        DeliveryPartnerContract.partner_id == user.id, DeliveryPartnerContract.active.is_(True)))
    if not contract:
        raise HTTPException(403, "Delivery contract is inactive")
    RestaurantUser = aliased(User); SupplierUser = aliased(User)
    rows = db.execute(select(DeliveryShipment, ProcurementOrder, Requirement, RestaurantUser, SupplierUser)
        .join(ProcurementOrder, ProcurementOrder.id == DeliveryShipment.order_id)
        .join(Requirement, Requirement.id == ProcurementOrder.requirement_id)
        .join(RestaurantUser, RestaurantUser.id == ProcurementOrder.restaurant_id)
        .join(SupplierUser, SupplierUser.id == ProcurementOrder.supplier_id)
        .where(DeliveryShipment.partner_id == user.id,
               DeliveryShipment.status.in_({"assigned", "picked_up", "in_transit"}))
        .order_by(Requirement.delivery_date, ProcurementOrder.supplier_id, DeliveryShipment.id)).all()
    # Explicit aliases keep restaurant and supplier identities distinct in this multi-account join.
    if not rows:
        return {"routes": [], "unassigned": [], "message": "No deliveries are assigned to this partner."}
    groups = {}
    unassigned = []
    for shipment, order, requirement, restaurant, supplier in rows:
        if None in (supplier.latitude, supplier.longitude, restaurant.latitude, restaurant.longitude):
            unassigned.append({"shipment_id": shipment.id, "order_id": order.id,
                               "reason": "Supplier or restaurant location is missing"})
            continue
        groups.setdefault((supplier.id, requirement.delivery_date), []).append(
            (shipment, order, requirement, restaurant, supplier))
    routes = []
    try:
        for (supplier_id, route_date), deliveries in groups.items():
            supplier = deliveries[0][4]
            request = {"vehicles": [{"id": user.id, "description": user.business_name,
                "profile": "driving-car", "start": [supplier.longitude, supplier.latitude],
                "end": [supplier.longitude, supplier.latitude]}],
                "jobs": [{"id": shipment.id, "description": requirement.ingredient,
                          "location": [restaurant.longitude, restaurant.latitude], "service": 120}
                         for shipment, order, requirement, restaurant, _supplier in deliveries]}
            result = registry.predict("route_optimization", request)
            jobs = {shipment.id: (shipment, order, requirement, restaurant)
                    for shipment, order, requirement, restaurant, _supplier in deliveries}
            for raw_route in result.get("routes", []):
                stops = []
                for step in raw_route.get("steps", []):
                    if step.get("type") != "job" or step.get("id") not in jobs: continue
                    shipment, order, requirement, restaurant = jobs[step["id"]]
                    stops.append({"shipment_id": shipment.id, "order_id": order.id,
                        "restaurant_id": restaurant.id, "restaurant": restaurant.business_name,
                        "latitude": restaurant.latitude, "longitude": restaurant.longitude,
                        "ingredient": requirement.ingredient, "quantity": order.quantity, "unit": requirement.unit,
                        "delivery_date": route_date.isoformat(), "stop_order": len(stops)+1})
                route = {"partner_name": user.business_name, "supplier_id": supplier.id,
                    "supplier": supplier.business_name, "route_date": route_date.isoformat(),
                    "start_location": [supplier.latitude, supplier.longitude], "stops": stops,
                    "geometry": raw_route.get("geometry"),
                    "distance_km": round(raw_route["distance"]/1000, 2) if isinstance(raw_route.get("distance"),(int,float)) else None,
                    "travel_minutes": round(raw_route["duration"]/60, 1) if isinstance(raw_route.get("duration"),(int,float)) else None}
                old_plans = list(db.scalars(select(ContractedRoutePlan).where(
                    ContractedRoutePlan.partner_id == user.id, ContractedRoutePlan.supplier_id == supplier.id,
                    ContractedRoutePlan.route_date == route_date)))
                for old in old_plans:
                    db.execute(ContractedRouteStop.__table__.delete().where(ContractedRouteStop.plan_id == old.id))
                    db.delete(old)
                plan = ContractedRoutePlan(partner_id=user.id, supplier_id=supplier.id,
                    route_date=route_date, result_json=json.dumps(route))
                db.add(plan); db.flush()
                for stop in stops:
                    db.add(ContractedRouteStop(plan_id=plan.id, shipment_id=stop["shipment_id"], stop_index=stop["stop_order"]))
                routes.append({**route, "plan_id": plan.id})
        db.commit()
    except RuntimeError as exc:
        db.rollback()
        raise HTTPException(503, str(exc)) from exc
    except Exception as exc:
        db.rollback()
        logger.exception("Contracted partner route optimization failed", extra={"partner_id": user.id})
        raise HTTPException(502, "Partner route optimization failed; retry after checking locations and routing service") from exc
    return {"routes": routes, "unassigned": unassigned,
            "assigned_count": sum(len(route["stops"]) for route in routes),
            "message": "Routes optimized by delivery date and supplier pickup. Delivery capacity is managed by the contracted partner."}


@app.patch("/api/deliveries/{shipment_id}/status")
def update_partner_delivery_status(shipment_id: int, payload: ShipmentStatusUpdate,
                                  user: User = Depends(require_role("delivery_partner")), db: Session = Depends(get_db)):
    transitions = {"assigned": {"picked_up", "cancelled"}, "picked_up": {"in_transit"}, "in_transit": {"delivered"}}
    shipment = db.scalar(select(DeliveryShipment).where(DeliveryShipment.id == shipment_id,
                                                        DeliveryShipment.partner_id == user.id).with_for_update())
    if not shipment:
        raise HTTPException(404, "Delivery assignment not found")
    if payload.status not in transitions.get(shipment.status, set()):
        raise HTTPException(409, "Invalid delivery status transition")
    shipment.status = payload.status
    order = db.get(ProcurementOrder, shipment.order_id)
    order.delivery_status = "dispatched" if payload.status in {"picked_up", "in_transit"} else "delivered" if payload.status == "delivered" else order.delivery_status
    db.commit()
    return {"shipment_id": shipment.id, "order_id": order.id, "status": shipment.status}


@app.get("/api/orders/{order_id}/delivery")
def restaurant_delivery_tracking(order_id: int, user: User = Depends(require_role("restaurant")), db: Session = Depends(get_db)):
    order = db.scalar(select(ProcurementOrder).where(ProcurementOrder.id == order_id,
        ProcurementOrder.restaurant_id == user.id))
    if not order:
        raise HTTPException(404, "Order not found")
    shipment = db.scalar(select(DeliveryShipment).where(DeliveryShipment.order_id == order_id))
    if not shipment:
        raise HTTPException(404, "Delivery has not yet been assigned by CPSID")
    partner = db.get(User, shipment.partner_id)
    route_stop = db.scalar(select(ContractedRouteStop).join(DeliveryShipment,
        DeliveryShipment.id == ContractedRouteStop.shipment_id).where(DeliveryShipment.order_id == order_id)
        .order_by(ContractedRouteStop.id.desc()))
    route = None
    if route_stop:
        plan = db.get(ContractedRoutePlan, route_stop.plan_id)
        if plan:
            data = json.loads(plan.result_json)
            route = {**data, "stops": [stop for stop in data.get("stops", []) if stop.get("order_id") == order_id]}
    return {"order_id": order.id, "delivery_status": shipment.status,
            "partner": partner.business_name if partner else None,
            "restaurant_latitude": user.latitude, "restaurant_longitude": user.longitude,
            "route": route}


def _account_records(user: User, db: Session, include_archived: bool = False):
    if user.role == "restaurant":
        rows = list(db.scalars(select(SavedRestaurantIngredient).where(SavedRestaurantIngredient.restaurant_id == user.id).order_by(SavedRestaurantIngredient.created_at.desc())))
        records = [{"id": r.id, "kind": "saved_ingredient", "ingredient": r.ingredient, "quantity": r.quantity,
                    "unit": r.unit, "delivery_date": r.delivery_date.isoformat(), "budget": r.budget,
                    "status": "saved" if r.active else "archived", "created_at": r.created_at, "archived": not r.active} for r in rows]
    else:
        rows = list(db.scalars(select(Listing).where(Listing.supplier_id == user.id).order_by(Listing.id.desc())))
        records = [{"id": r.id, "kind": "listing", "ingredient": r.ingredient, "stock": r.stock, "unit": r.unit,
                    "price": r.price, "moq": r.moq, "lead_time_days": r.lead_time_days,
                    "delivery_capacity": r.delivery_capacity, "active": r.active, "status": "active" if r.active else "archived",
                    "created_at": None, "archived": not r.active} for r in rows]
    return [record for record in records if include_archived or not record["archived"]]


@app.get("/api/ingredients/records")
def manager_records(q: str = "", include_archived: bool = False, archived_only: bool = False, offset: int = Query(0, ge=0),
                    limit: int = Query(50, ge=1, le=100), user: User = Depends(require_role("restaurant", "supplier")),
                    db: Session = Depends(get_db)):
    records = _account_records(user, db, include_archived)
    if archived_only:
        records = [r for r in records if r["archived"]]
    if q.strip():
        needle = q.strip().casefold()
        records = [r for r in records if needle in r["ingredient"].casefold()]
    total = len(records)
    return {"items": records[offset:offset + limit], "total": total, "offset": offset, "limit": limit}


@app.get("/api/ingredients/existing")
def existing_ingredients(q: str = "", category: str | None = None, unit_filter: str | None = None,
                         offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
                         user: User = Depends(require_role("restaurant", "supplier")), db: Session = Depends(get_db)):
    records = _account_records(user, db)
    standards, aliases = catalogue_index(db)
    needle = q.strip().casefold()
    own = {}
    for record in records:
        canonical = canonical_key(record["ingredient"], standards, aliases)
        matched_name = record["ingredient"].casefold()
        if canonical in standards:
            standard = standards[canonical]
            matched_name += " " + standard.standard_name.casefold()
            matched_name += " " + " ".join(a.alias.casefold() for a in db.scalars(select(IngredientAlias).where(
                IngredientAlias.ingredient_id == standard.id, IngredientAlias.verified.is_(True))))
        catalog_category = standards[canonical].category if canonical in standards else "Other"
        if (not needle or needle in matched_name or needle in catalog_category.casefold()) and \
                (not category or category.casefold() in catalog_category.casefold()) and \
                (not unit_filter or unit_filter.casefold() == record["unit"].casefold()):
            key = (canonical, record["unit"].casefold())
            own.setdefault(key, {"source": "account", "ingredient": record["ingredient"], "unit": record["unit"],
                                 "category": catalog_category, "compatible_units": [record["unit"]]})
    catalog = list(db.scalars(select(IngredientCatalog).where(IngredientCatalog.verified.is_(True)).order_by(IngredientCatalog.standard_name)))
    output = list(own.values())
    for item in catalog:
        alias_rows = list(db.scalars(select(IngredientAlias).where(IngredientAlias.ingredient_id == item.id, IngredientAlias.verified.is_(True))))
        names = [item.standard_name, *[a.alias for a in alias_rows]]
        if (not needle or any(needle in name.casefold() for name in names) or needle in item.category.casefold()) and \
                (not category or category.casefold() in item.category.casefold()):
            for compatible_unit in json.loads(item.compatible_units):
                if (item.normalized_name, compatible_unit.casefold()) not in own:
                    output.append({"source": "catalogue", "ingredient": item.standard_name,
                                   "unit": compatible_unit, "category": item.category, "compatible_units": json.loads(item.compatible_units),
                                   "aliases": [a.alias for a in alias_rows]})
    if unit_filter:
        output = [entry for entry in output if entry["unit"].casefold() == unit_filter.casefold()]
    total = len(output)
    return {"items": output[offset:offset + limit], "total": total, "offset": offset, "limit": limit,
            "categories": sorted({item.category for item in db.scalars(select(IngredientCatalog).where(IngredientCatalog.verified.is_(True)))}),
            "units": sorted({u for item in db.scalars(select(IngredientCatalog).where(IngredientCatalog.verified.is_(True))) for u in json.loads(item.compatible_units)})}


@app.get("/api/ingredients/catalogue")
def get_ingredient_catalogue(q: str = "", category: str | None = None, include_pending: bool = False,
                             offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100),
                             user: User = Depends(current_user), db: Session = Depends(get_db)):
    if include_pending and user.role != "admin":
        raise HTTPException(403, "Only catalogue administrators can view pending suggestions")
    query = select(IngredientCatalog)
    if not include_pending:
        query = query.where(IngredientCatalog.verified.is_(True))
    if category:
        query = query.where(IngredientCatalog.category.ilike(category.strip()))
    rows = list(db.scalars(query.order_by(IngredientCatalog.standard_name)))
    if q.strip():
        needle = q.strip().casefold()
        rows = [item for item in rows if needle in item.standard_name.casefold() or needle in item.category.casefold() or any(
            needle in alias.alias.casefold() for alias in db.scalars(select(IngredientAlias).where(
                IngredientAlias.ingredient_id == item.id,
                IngredientAlias.verified.is_(True) if not include_pending else True)))]
    total = len(rows)
    page = rows[offset:offset + limit]
    return {"items": [{"id": item.id, "standard_name": item.standard_name, "category": item.category,
                        "compatible_units": json.loads(item.compatible_units), "verified": item.verified,
                        "aliases": [a.alias for a in db.scalars(select(IngredientAlias).where(
                            IngredientAlias.ingredient_id == item.id,
                            IngredientAlias.verified.is_(True) if not include_pending else True))],
                        "alias_items": [{"id": a.id, "alias": a.alias, "verified": a.verified} for a in db.scalars(select(IngredientAlias).where(
                            IngredientAlias.ingredient_id == item.id,
                            IngredientAlias.verified.is_(True) if not include_pending else True))]} for item in page],
            "total": total, "offset": offset, "limit": limit}


@app.post("/api/ingredients/catalogue/suggestions", status_code=201)
def suggest_ingredient(payload: IngredientCatalogSuggestion, user: User = Depends(require_role("restaurant", "supplier")),
                       db: Session = Depends(get_db)):
    normalized = normalize_name(payload.standard_name)
    units = [unit.strip() for unit in payload.compatible_units]
    alias_names = [normalize_name(a) for a in payload.aliases if a.strip()]
    if any(not unit or len(unit) > 32 for unit in units) or len({unit.casefold() for unit in units}) != len(units):
        raise HTTPException(422, "Compatible units must be unique values of at most 32 characters")
    if normalized in alias_names or len(set(alias_names)) != len(alias_names):
        raise HTTPException(422, "Aliases must be unique and distinct from the standardized name")
    standards, aliases = catalogue_index(db)
    if normalized in standards or normalized in aliases:
        raise HTTPException(409, "A verified catalogue entry or alias already matches this name; review it before suggesting a new entry")
    if db.scalar(select(IngredientCatalog).where(IngredientCatalog.normalized_name == normalized)):
        raise HTTPException(409, "A suggestion for this standardized name is already pending")
    existing_alias = next((name for name in alias_names if name in standards or name in aliases or db.scalar(
        select(IngredientCatalog).where(IngredientCatalog.normalized_name == name)) or db.scalar(
        select(IngredientAlias).where(IngredientAlias.normalized_alias == name))), None)
    if existing_alias:
        raise HTTPException(409, "An alias conflicts with an existing catalogue entry; ambiguous names are not merged")
    item = IngredientCatalog(standard_name=payload.standard_name.strip(), normalized_name=normalized,
                             category=payload.category.strip(), compatible_units=json.dumps(units),
                             verified=False, suggested_by_id=user.id)
    db.add(item); db.flush()
    for alias in payload.aliases:
        if alias.strip():
            db.add(IngredientAlias(ingredient_id=item.id, alias=alias.strip(),
                                   normalized_alias=normalize_name(alias), verified=False))
    db.commit(); db.refresh(item)
    return {"id": item.id, "standard_name": item.standard_name, "category": item.category,
            "compatible_units": units, "verified": item.verified, "status": "pending_review"}


@app.patch("/api/ingredients/catalogue/{ingredient_id}/verify")
def verify_ingredient(ingredient_id: int, user: User = Depends(require_role("admin")), db: Session = Depends(get_db)):
    item = db.get(IngredientCatalog, ingredient_id)
    if not item:
        raise HTTPException(404, "Catalogue suggestion not found")
    item.verified = True
    db.commit(); db.refresh(item)
    return {"id": item.id, "standard_name": item.standard_name, "verified": item.verified}


@app.patch("/api/ingredients/catalogue/aliases/{alias_id}/verify")
def verify_ingredient_alias(alias_id: int, user: User = Depends(require_role("admin")), db: Session = Depends(get_db)):
    alias = db.get(IngredientAlias, alias_id)
    if not alias or not alias.ingredient.verified:
        raise HTTPException(404, "Verified catalogue ingredient not found")
    alias.verified = True
    db.commit(); db.refresh(alias)
    return {"id": alias.id, "alias": alias.alias, "verified": alias.verified}


@app.post("/api/ingredients/bulk")
def bulk_add_ingredients(payload: IngredientBulkRequest, user: User = Depends(require_role("restaurant", "supplier")),
                        db: Session = Depends(get_db)):
    if len(payload.model_dump_json().encode("utf-8")) > 2 * 1024 * 1024:
        raise HTTPException(413, "Bulk requests are limited to 2 MB")
    existing = _account_records(user, db, include_archived=True)
    standards, aliases = catalogue_index(db)
    seen: dict[tuple[str, str], int] = {}
    results, created = [], []
    for row_number, raw in enumerate(payload.rows, 1):
        cleaned, errors = validate_row(raw, user.role, standards, aliases)
        if errors:
            results.append({"row": row_number, "status": "invalid", "errors": errors}); continue
        duplicate = find_duplicate(cleaned, user.role, existing, standards, aliases, seen)
        if duplicate is not None:
            results.append({"row": row_number, "status": "duplicate", "duplicate_of": duplicate,
                            "errors": ["The same ingredient and unit already exists; no record was overwritten."]}); continue
        if user.role == "restaurant":
            row = SavedRestaurantIngredient(**cleaned, restaurant_id=user.id)
        else:
            row = Listing(**cleaned, supplier_id=user.id)
        db.add(row); created.append((row_number, row))
    try:
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.exception("Bulk ingredient transaction failed", extra={"account_id": user.id})
        raise HTTPException(500, "Bulk save failed; no rows were committed. Please retry or contact support.") from exc
    for row_number, row in created:
        db.refresh(row)
        results.append({"row": row_number, "status": "created", "id": row.id})
    results.sort(key=lambda item: item["row"])
    return {"total": len(results), "created": len(created), "invalid": sum(r["status"] == "invalid" for r in results),
            "duplicates": sum(r["status"] == "duplicate" for r in results), "results": results}


@app.get("/api/ingredients/previous")
def previous_ingredient_lists(user: User = Depends(require_role("restaurant", "supplier")), db: Session = Depends(get_db)):
    rows = _account_records(user, db, include_archived=False)[:500]
    groups: dict[str, list[dict]] = {}
    for row in rows:
        created = row.get("created_at")
        day = created.date().isoformat() if isinstance(created, datetime) else (created or "Previous records")
        groups.setdefault(day, []).append(row)
    return [{"title": f"List from {day}", "date": day, "rows": values} for day, values in groups.items()]


@app.post("/api/ingredients/bulk-update")
def bulk_update_ingredients(payload: IngredientBulkUpdate, user: User = Depends(require_role("restaurant", "supplier")),
                            db: Session = Depends(get_db)):
    allowed = {"quantity", "delivery_date", "budget"} if user.role == "restaurant" else {
        "stock", "price", "moq", "lead_time_days", "delivery_capacity"}
    if not payload.changes or set(payload.changes) - allowed:
        raise HTTPException(422, f"Bulk edit supports only: {', '.join(sorted(allowed))}")
    results, changed = [], []
    for record_id in dict.fromkeys(payload.ids):
        record = db.get(SavedRestaurantIngredient if user.role == "restaurant" else Listing, record_id)
        owner_id = getattr(record, "restaurant_id", None) if user.role == "restaurant" else getattr(record, "supplier_id", None)
        if not record or owner_id != user.id:
            results.append({"id": record_id, "status": "failed", "reason": "Record not found for this account."}); continue
        data = {"ingredient": record.ingredient, "unit": record.unit}
        if user.role == "restaurant":
            data.update(quantity=record.quantity, delivery_date=record.delivery_date, budget=record.budget)
            data.update(payload.changes)
            checked, errors = validate_row(data, "restaurant", {}, {})
        else:
            data.update(stock=record.stock, price=record.price, moq=record.moq,
                        lead_time_days=record.lead_time_days, delivery_capacity=record.delivery_capacity)
            data.update(payload.changes)
            checked, errors = validate_row(data, "supplier", {}, {})
        if errors:
            results.append({"id": record_id, "status": "failed", "reason": "; ".join(errors)}); continue
        for field in payload.changes:
            setattr(record, field, checked[field])
        changed.append(record_id)
        results.append({"id": record_id, "status": "updated"})
    try:
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.exception("Bulk ingredient update transaction failed", extra={"account_id": user.id})
        raise HTTPException(500, "Bulk update failed; no changes were committed.") from exc
    return {"updated": len(changed), "failed": sum(row["status"] == "failed" for row in results), "results": results}


@app.post("/api/ingredients/archive")
def manage_ingredient_records(payload: IngredientArchiveRequest, user: User = Depends(require_role("restaurant", "supplier")),
                              db: Session = Depends(get_db)):
    results = []
    for record_id in dict.fromkeys(payload.ids):
        if user.role == "restaurant":
            record = db.get(SavedRestaurantIngredient, record_id)
            if not record or record.restaurant_id != user.id:
                results.append({"id": record_id, "status": "failed", "reason": "Record not found for this account."}); continue
            if payload.action == "archive":
                if not record.active:
                    results.append({"id": record_id, "status": "skipped", "reason": "Already archived."}); continue
                record.active = False
                results.append({"id": record_id, "status": "archived"})
            elif payload.action == "restore":
                record.active = True
                results.append({"id": record_id, "status": "restored"})
            else:
                db.delete(record)
                results.append({"id": record_id, "status": "deleted"})
        else:
            record = db.get(Listing, record_id)
            if not record or record.supplier_id != user.id:
                results.append({"id": record_id, "status": "failed", "reason": "Record not found for this account."}); continue
            linked = db.scalar(select(ProcurementOrder.id).where(ProcurementOrder.listing_id == record_id).limit(1))
            if payload.action == "archive":
                record.active = False; state = "archived"
            elif payload.action == "restore":
                record.active = True; state = "restored"
            elif linked:
                record.active = False; state = "archived"
            else:
                db.delete(record); state = "deleted"
            results.append({"id": record_id, "status": state,
                            **({"reason": "Linked order history retained; listing was archived."} if linked and payload.action == "delete" else {})})
    db.commit()
    return {"succeeded": sum(r["status"] in {"archived", "restored", "deleted"} for r in results),
            "failed": sum(r["status"] == "failed" for r in results), "results": results}


@app.get("/api/ingredients/drafts")
def list_ingredient_drafts(user: User = Depends(require_role("restaurant", "supplier")), db: Session = Depends(get_db)):
    drafts = db.scalars(select(IngredientDraft).where(IngredientDraft.owner_id == user.id, IngredientDraft.role == user.role).order_by(IngredientDraft.updated_at.desc()))
    return [{"id": d.id, "title": d.title, "rows": json.loads(d.rows_json), "updated_at": d.updated_at} for d in drafts]


@app.post("/api/ingredients/drafts", status_code=201)
def save_ingredient_draft(payload: IngredientDraftCreate, user: User = Depends(require_role("restaurant", "supplier")), db: Session = Depends(get_db)):
    rows_json = json.dumps(payload.rows)
    if len(rows_json.encode("utf-8")) > 2 * 1024 * 1024: raise HTTPException(413, "Drafts are limited to 2 MB")
    row = IngredientDraft(owner_id=user.id, role=user.role, title=payload.title.strip(), rows_json=rows_json)
    db.add(row); db.commit(); db.refresh(row)
    return {"id": row.id, "title": row.title, "rows": json.loads(row.rows_json), "updated_at": row.updated_at}


@app.get("/api/ingredients/drafts/{draft_id}")
def get_ingredient_draft(draft_id: int, user: User = Depends(require_role("restaurant", "supplier")), db: Session = Depends(get_db)):
    row = db.scalar(select(IngredientDraft).where(IngredientDraft.id == draft_id, IngredientDraft.owner_id == user.id, IngredientDraft.role == user.role))
    if not row: raise HTTPException(404, "Draft not found")
    return {"id": row.id, "title": row.title, "rows": json.loads(row.rows_json), "updated_at": row.updated_at}


@app.put("/api/ingredients/drafts/{draft_id}")
def update_ingredient_draft(draft_id: int, payload: IngredientDraftCreate, user: User = Depends(require_role("restaurant", "supplier")), db: Session = Depends(get_db)):
    row = db.scalar(select(IngredientDraft).where(IngredientDraft.id == draft_id, IngredientDraft.owner_id == user.id, IngredientDraft.role == user.role))
    if not row: raise HTTPException(404, "Draft not found")
    rows_json = json.dumps(payload.rows)
    if len(rows_json.encode("utf-8")) > 2 * 1024 * 1024: raise HTTPException(413, "Drafts are limited to 2 MB")
    row.title = payload.title.strip(); row.rows_json = rows_json
    db.commit(); db.refresh(row)
    return {"id": row.id, "title": row.title, "updated_at": row.updated_at}


@app.delete("/api/ingredients/drafts/{draft_id}", status_code=204)
def delete_ingredient_draft(draft_id: int, user: User = Depends(require_role("restaurant", "supplier")), db: Session = Depends(get_db)):
    row = db.scalar(select(IngredientDraft).where(IngredientDraft.id == draft_id, IngredientDraft.owner_id == user.id, IngredientDraft.role == user.role))
    if not row: raise HTTPException(404, "Draft not found")
    db.delete(row); db.commit()


def _manager_headers(role: str) -> list[str]:
    return (["ingredient", "quantity", "unit", "delivery_date", "budget"] if role == "restaurant" else
            ["ingredient", "stock", "unit", "price", "moq", "lead_time_days", "delivery_capacity"])


def _preview_import_rows(raw_rows: list[dict], role: str, user: User, db: Session) -> tuple[list[dict], dict]:
    standards, aliases = catalogue_index(db)
    existing = _account_records(user, db, include_archived=True)
    seen: dict[tuple[str, str], int] = {}
    preview, valid = [], 0
    for index, raw in enumerate(raw_rows, 1):
        cleaned, errors = validate_row(raw, role, standards, aliases)
        if errors:
            state = "invalid"
        else:
            duplicate = find_duplicate(cleaned, role, existing, standards, aliases, seen)
            if duplicate is not None:
                errors = [f"Duplicate ingredient and unit; existing record or earlier row reference {duplicate}."]
                state = "duplicate"
            else:
                state = "valid"; valid += 1
        preview.append({"row": index + 2, "data": raw, "cleaned": cleaned, "status": state, "errors": errors})
    invalid = sum(item["status"] == "invalid" for item in preview)
    duplicates = sum(item["status"] == "duplicate" for item in preview)
    errors_by_row = [" ".join(item["errors"]).casefold() for item in preview]
    summary = {"total": len(preview), "valid": valid, "invalid": invalid, "duplicates": duplicates,
               "missing_fields": sum(any("Field required" in e for e in item["errors"]) for item in preview),
               "missing_required_fields": sum(any("field required" in e.casefold() for e in item["errors"]) for item in preview),
               "invalid_numbers": sum(any(word in message for word in ("greater than", "number", "whole number", "finite", "integer")) for message in errors_by_row),
               "invalid_quantities": sum(any(word in message for word in ("quantity", "stock", "moq", "lead_time_days")) and any(word in message for word in ("greater than", "number", "integer")) for message in errors_by_row),
               "invalid_prices_or_budgets": sum(any(word in message for word in ("price", "budget")) and any(word in message for word in ("greater than", "number", "whole number", "integer")) for message in errors_by_row),
               "incompatible_units": sum("incompatible unit" in message for message in errors_by_row),
               "invalid_dates": sum(any("date" in e.lower() for e in item["errors"]) for item in preview),
               "review": sum(item["status"] != "valid" for item in preview)}
    return preview, summary


def _parse_import_file(filename: str, content: bytes, role: str) -> list[dict]:
    extension = Path(filename).suffix.casefold()
    if extension not in {".csv", ".xlsx"}:
        raise HTTPException(415, "Upload a .csv or .xlsx file")
    headers = _manager_headers(role)
    if extension == ".csv":
        try:
            reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig")))
            actual = [str(h or "").strip().casefold() for h in (reader.fieldnames or [])]
            if not actual:
                raise HTTPException(422, "The CSV file is empty or has no header row")
            if len(actual) != len(set(actual)):
                raise HTTPException(422, "The CSV file contains duplicate column headers")
            missing = [h for h in headers if h not in actual]
            if missing:
                raise HTTPException(422, f"Missing required columns: {', '.join(missing)}")
            raw_rows = []
            for row in reader:
                if not any(value and str(value).strip() for value in row.values()):
                    continue
                raw_rows.append({header.strip().casefold(): value.strip() if isinstance(value, str) else value for header, value in row.items() if header})
                if len(raw_rows) > 500:
                    raise HTTPException(413, "Imports are limited to 500 data rows")
            return raw_rows
        except UnicodeDecodeError as exc:
            raise HTTPException(422, "CSV must use UTF-8 encoding") from exc
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            if sum(info.file_size for info in archive.infolist()) > 20 * 1024 * 1024:
                raise HTTPException(413, "Uncompressed workbook size exceeds the 20 MB safety limit")
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=False)
        sheet = workbook.active
        values = sheet.iter_rows(values_only=True)
        first = next(values, None)
        actual = [str(value or "").strip().casefold() for value in (first or [])]
        if not actual:
            raise HTTPException(422, "The Excel file is empty or has no header row")
        if len(actual) != len(set(actual)):
            raise HTTPException(422, "The Excel file contains duplicate column headers")
        missing = [h for h in headers if h not in actual]
        if missing:
            raise HTTPException(422, f"Missing required columns: {', '.join(missing)}")
        raw_rows = []
        for row in values:
            if not any(value is not None and str(value).strip() for value in row):
                continue
            data = {header: value for header, value in zip(actual, row) if header}
            if any(isinstance(value, str) and value.lstrip().startswith("=") for value in data.values()):
                data["__formula_error"] = True
            raw_rows.append(data)
            if len(raw_rows) > 500:
                raise HTTPException(413, "Imports are limited to 500 data rows")
        workbook.close()
        return raw_rows
    except zipfile.BadZipFile as exc:
        raise HTTPException(422, "The uploaded .xlsx file is not a valid Excel workbook") from exc


def _csv_safe(value: Any) -> str:
    text = "" if value is None else str(value)
    if text.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


@app.get("/api/ingredients/template")
def ingredient_template(format: str = Query("csv", pattern="^(csv|xlsx)$"), user: User = Depends(require_role("restaurant", "supplier"))):
    headers = _manager_headers(user.role)
    filename = f"cpsid-{user.role}-ingredients-template.{format}"
    if format == "csv":
        output = io.StringIO(); writer = csv.writer(output, lineterminator="\r\n"); writer.writerow(headers)
        data, media = output.getvalue(), "text/csv"
    else:
        workbook = Workbook(); sheet = workbook.active; sheet.title = "Ingredients"; sheet.append(headers)
        buffer = io.BytesIO(); workbook.save(buffer); data, media = buffer.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return StreamingResponse(iter([data if isinstance(data, bytes) else data.encode("utf-8")]), media_type=media,
                                headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.post("/api/ingredients/import/preview", status_code=201)
async def preview_ingredient_import(file: UploadFile = File(...), user: User = Depends(require_role("restaurant", "supplier")),
                                   db: Session = Depends(get_db)):
    filename = re.split(r"[\\/]", file.filename or "ingredients.csv")[-1][:255]
    filename = re.sub(r"[^A-Za-z0-9._-]", "_", filename) or "ingredients.csv"
    content = await file.read(2 * 1024 * 1024 + 1)
    if len(content) > 2 * 1024 * 1024:
        raise HTTPException(413, "Upload exceeds the 2 MB limit")
    raw = _parse_import_file(filename, content, user.role)
    preview, summary = _preview_import_rows(raw, user.role, user, db)
    batch = IngredientImportBatch(owner_id=user.id, role=user.role, filename=filename,
                                  rows_json=json.dumps(preview, default=str), summary_json=json.dumps(summary), status="preview")
    db.add(batch); db.commit(); db.refresh(batch)
    return {"batch_id": batch.id, "filename": filename, "status": batch.status, "summary": summary, "rows": preview}


@app.get("/api/ingredients/import/{batch_id:int}")
def get_ingredient_import_preview(batch_id: int, user: User = Depends(require_role("restaurant", "supplier")), db: Session = Depends(get_db)):
    batch = db.scalar(select(IngredientImportBatch).where(IngredientImportBatch.id == batch_id,
        IngredientImportBatch.owner_id == user.id, IngredientImportBatch.role == user.role))
    if not batch: raise HTTPException(404, "Import preview not found")
    return {"batch_id": batch.id, "filename": batch.filename, "status": batch.status,
            "summary": json.loads(batch.summary_json), "rows": json.loads(batch.rows_json)}


@app.patch("/api/ingredients/import/{batch_id:int}")
def correct_ingredient_import(batch_id: int, payload: IngredientDraftCreate,
                              user: User = Depends(require_role("restaurant", "supplier")), db: Session = Depends(get_db)):
    batch = db.scalar(select(IngredientImportBatch).where(IngredientImportBatch.id == batch_id,
        IngredientImportBatch.owner_id == user.id, IngredientImportBatch.role == user.role, IngredientImportBatch.status == "preview"))
    if not batch: raise HTTPException(404, "Import preview not found")
    raw_rows = payload.rows
    preview, summary = _preview_import_rows(raw_rows, user.role, user, db)
    batch.rows_json = json.dumps(preview, default=str); batch.summary_json = json.dumps(summary)
    db.commit()
    return {"batch_id": batch.id, "status": batch.status, "summary": summary, "rows": preview}


@app.post("/api/ingredients/import/{batch_id:int}/confirm")
def confirm_ingredient_import(batch_id: int, user: User = Depends(require_role("restaurant", "supplier")), db: Session = Depends(get_db)):
    batch = db.scalar(select(IngredientImportBatch).where(IngredientImportBatch.id == batch_id,
        IngredientImportBatch.owner_id == user.id, IngredientImportBatch.role == user.role))
    if not batch: raise HTTPException(404, "Import preview not found")
    if batch.status != "preview": raise HTTPException(409, "This import has already been confirmed or cancelled")
    previews = json.loads(batch.rows_json)
    standards, aliases = catalogue_index(db)
    existing = _account_records(user, db, include_archived=True)
    seen: dict[tuple[str, str], int] = {}
    results, pending = [], []
    for preview in previews:
        cleaned, errors = validate_row(preview["data"], user.role, standards, aliases)
        if errors:
            results.append({"row": preview["row"], "status": "failed", "reason": "; ".join(errors)}); continue
        duplicate = find_duplicate(cleaned, user.role, existing, standards, aliases, seen)
        if duplicate is not None:
            results.append({"row": preview["row"], "status": "skipped", "reason": f"Duplicate record/reference {duplicate}."}); continue
        record = SavedRestaurantIngredient(**cleaned, restaurant_id=user.id) if user.role == "restaurant" else Listing(**cleaned, supplier_id=user.id)
        db.add(record); pending.append((preview["row"], record))
    for row_number, record in pending:
        db.flush()
        results.append({"row": row_number, "status": "created", "id": record.id})
    results.sort(key=lambda item: item["row"])
    summary = {"total": len(previews), "created": len(pending), "updated": 0,
               "skipped": sum(r["status"] == "skipped" for r in results),
               "failed": sum(r["status"] == "failed" for r in results), "results": results}
    outcome_by_row = {r["row"]: r for r in results}
    for preview in previews:
        outcome = outcome_by_row.get(preview["row"], {})
        preview["status"] = outcome.get("status", preview["status"])
        preview["errors"] = [outcome["reason"]] if outcome.get("reason") else []
    batch.status = "completed"; batch.summary_json = json.dumps(summary)
    batch.rows_json = json.dumps(previews, default=str)
    try:
        db.commit()
    except Exception as exc:
        db.rollback()
        logger.exception("Confirmed ingredient import transaction failed", extra={"account_id": user.id, "batch_id": batch_id})
        raise HTTPException(500, "Import failed and no records were committed. Please retry.") from exc
    return summary


@app.get("/api/ingredients/import/history")
def ingredient_import_history(user: User = Depends(require_role("restaurant", "supplier")), db: Session = Depends(get_db)):
    rows = db.scalars(select(IngredientImportBatch).where(IngredientImportBatch.owner_id == user.id,
        IngredientImportBatch.role == user.role).order_by(IngredientImportBatch.created_at.desc()).limit(100))
    return [{"id": row.id, "filename": row.filename, "status": row.status,
             "summary": json.loads(row.summary_json), "created_at": row.created_at} for row in rows]


@app.get("/api/ingredients/import/{batch_id:int}/errors.csv")
def ingredient_import_errors(batch_id: int, user: User = Depends(require_role("restaurant", "supplier")), db: Session = Depends(get_db)):
    batch = db.scalar(select(IngredientImportBatch).where(IngredientImportBatch.id == batch_id,
        IngredientImportBatch.owner_id == user.id, IngredientImportBatch.role == user.role))
    if not batch: raise HTTPException(404, "Import preview not found")
    writer_buffer = io.StringIO(); writer = csv.writer(writer_buffer, lineterminator="\r\n")
    writer.writerow([*_manager_headers(user.role), "status", "errors"])
    for row in json.loads(batch.rows_json):
        if row["status"] in {"invalid", "duplicate", "failed", "skipped"}:
            writer.writerow([_csv_safe(row.get("data", {}).get(key)) for key in _manager_headers(user.role)] + [
                _csv_safe(row["status"]), _csv_safe("; ".join(row.get("errors", [])))])
    return StreamingResponse(iter([writer_buffer.getvalue().encode("utf-8-sig")]), media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="cpsid-import-{batch_id}-errors.csv"'})


@app.delete("/api/ingredients/import/{batch_id:int}", status_code=204)
def cancel_ingredient_import(batch_id: int, user: User = Depends(require_role("restaurant", "supplier")), db: Session = Depends(get_db)):
    batch = db.scalar(select(IngredientImportBatch).where(IngredientImportBatch.id == batch_id,
        IngredientImportBatch.owner_id == user.id, IngredientImportBatch.role == user.role, IngredientImportBatch.status == "preview"))
    if not batch: raise HTTPException(404, "Import preview not found")
    batch.status = "cancelled"; db.commit()


@app.get("/api/ai/models")
def model_status(user: User = Depends(current_user)):
    return registry.status()


@app.post("/api/ai/models/reload")
def reload_models(user: User = Depends(require_role("supplier", "restaurant"))):
    # Authenticated operator endpoint; no model file is executed except via explicit registered adapters.
    return registry.reload()


def _live_pooling_result(db: Session, radius_km: float, min_restaurants: int) -> tuple[dict[str, Any], list[dict[str, Any]], dict[int, Requirement]]:
    archived = select(IngredientRecordArchive.id).where(
        IngredientRecordArchive.owner_id == Requirement.restaurant_id,
        IngredientRecordArchive.record_kind == "requirement",
        IngredientRecordArchive.record_id == Requirement.id,
    ).exists()
    records = db.execute(
        select(Requirement, User.latitude, User.longitude)
        .join(User, User.id == Requirement.restaurant_id)
        .where(Requirement.status == "open", ~archived)
        .order_by(Requirement.id)
    ).all()
    standards, aliases = catalogue_index(db)
    requirements = []
    requirement_map: dict[int, Requirement] = {}
    for requirement, latitude, longitude in records:
        requirement_map[requirement.id] = requirement
        ingredient_key = canonical_key(requirement.ingredient, standards, aliases)
        catalogue_item = standards.get(ingredient_key)
        requirements.append({
            "requirement_id": requirement.id,
            "restaurant_id": requirement.restaurant_id,
            "ingredient": catalogue_item.standard_name if catalogue_item else requirement.ingredient,
            "quantity": requirement.quantity,
            "unit": requirement.unit,
            "delivery_date": requirement.delivery_date,
            "latitude": latitude,
            "longitude": longitude,
        })
    if not requirements:
        return ({"groups": [], "allocations": [], "unpooled": [],
                 "message": "No open requirements are available for pooling."}, requirements, requirement_map)
    result = registry.predict("order_pooling", {
        "requirements": requirements,
        "radius_km": radius_km,
        "min_restaurants": min_restaurants,
    })
    return result, requirements, requirement_map


def _distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (lat1, lon1, lat2, lon2))
    delta_lat, delta_lon = lat2 - lat1, lon2 - lon1
    value = math.sin(delta_lat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(delta_lon / 2) ** 2
    return 6371.0088 * 2 * math.asin(min(1, math.sqrt(value)))


def _supplier_recommendations(groups: list[dict[str, Any]], allocations: list[dict[str, Any]],
                              requirements: list[dict[str, Any]], requirement_map: dict[int, Requirement],
                              db: Session) -> list[dict[str, Any]]:
    """Rank genuine supplier listings for pooled quantities and discount targets."""
    req_input = {row["requirement_id"]: row for row in requirements}
    by_group: dict[str, list[dict[str, Any]]] = {}
    for row in allocations:
        by_group.setdefault(row["group_id"], []).append(row)
    catalog, aliases = catalogue_index(db)
    listings = db.execute(select(Listing, User).join(User, User.id == Listing.supplier_id)
                          .where(Listing.active.is_(True))).all()
    recommendations = []
    for group in groups:
        members = by_group.get(group["group_id"], [])
        coords = [req_input[row["requirement_id"]] for row in members
                  if req_input[row["requirement_id"]].get("latitude") is not None]
        if not coords:
            recommendations.append({"group_id": group["group_id"], "candidates": [],
                                    "reason": "Restaurant locations are required to rank supplier distance."})
            continue
        center_lat = sum(row["latitude"] for row in coords) / len(coords)
        center_lon = sum(row["longitude"] for row in coords) / len(coords)
        total_quantity = float(group["total_pooled_quantity"])
        days_until_delivery = (date.fromisoformat(group["delivery_date"]) - date.today()).days
        candidates = []
        group_key = canonical_key(group["ingredient"], catalog, aliases)
        for listing, supplier in listings:
            if canonical_key(listing.ingredient, catalog, aliases) != group_key:
                continue
            if listing.unit.casefold() != group["unit"].casefold():
                continue
            if supplier.latitude is None or supplier.longitude is None:
                continue
            if listing.stock < total_quantity or listing.moq > total_quantity:
                continue
            if listing.delivery_capacity is not None and listing.delivery_capacity < total_quantity:
                continue
            if listing.lead_time_days > days_until_delivery:
                continue
            tier = listing.volume_discount
            target_hit = bool(tier and total_quantity >= tier.min_pooled_quantity)
            discount_percent = tier.discount_percent if target_hit else 0.0
            discounted_unit_price = round(listing.price * (1 - discount_percent / 100), 4)
            if any(requirement_map[row["requirement_id"]].budget is not None and
                   discounted_unit_price * requirement_map[row["requirement_id"]].quantity >
                   requirement_map[row["requirement_id"]].budget for row in members):
                continue
            distance = _distance_km(center_lat, center_lon, supplier.latitude, supplier.longitude)
            candidates.append({
                "listing_id": listing.id, "supplier_id": supplier.id, "supplier": supplier.business_name,
                "supplier_city": supplier.city, "supplier_distance_km": round(distance, 2),
                "unit_price": listing.price, "discount_percent": discount_percent,
                "discount_target_quantity": tier.min_pooled_quantity if tier else None,
                "discount_target_hit": target_hit, "discounted_unit_price": discounted_unit_price,
                "pooled_total": round(discounted_unit_price * total_quantity, 2),
                "estimated_savings": round((listing.price - discounted_unit_price) * total_quantity, 2),
                "stock": listing.stock, "lead_time_days": listing.lead_time_days,
                "ranking_reason": "Discount target met; lowest pooled cost, then distance and lead time"
                    if target_hit else "No discount target met; ranked by pooled cost, then distance and lead time",
            })
        candidates.sort(key=lambda item: (not item["discount_target_hit"], item["pooled_total"],
                                         item["supplier_distance_km"], item["lead_time_days"], item["supplier"].casefold()))
        recommendations.append({"group_id": group["group_id"], "candidates": candidates[:5],
                                "reason": None if candidates else
                                "No nearby listing meets pooled stock, capacity, date, and budget requirements."})
    return recommendations


@app.post("/api/ai/order-pooling")
def cooperative_order_pooling(radius_km: float = Query(default=5.0, gt=0, le=500),
                              min_restaurants: int = Query(default=2, ge=2, le=100),
                              user: User = Depends(require_role("restaurant")),
                              db: Session = Depends(get_db)):
    """Pool nearby demands and recommend genuine supplier offers without auto-submitting orders."""
    try:
        result, requirements, requirement_map = _live_pooling_result(db, radius_km, min_restaurants)
        all_allocations = result["allocations"]
        result["supplier_recommendations"] = _supplier_recommendations(
            result["groups"], all_allocations, requirements, requirement_map, db)
        # A restaurant may see its own allocations and pooled totals, but not
        # another account's requirement identifiers or allocation rows.
        own_allocations = [row for row in all_allocations if row["restaurant_id"] == user.id]
        visible_groups = {row["group_id"] for row in own_allocations}
        result["groups"] = [row for row in result["groups"] if row["group_id"] in visible_groups]
        result["supplier_recommendations"] = [row for row in result["supplier_recommendations"]
                                               if row["group_id"] in visible_groups]
        result["allocations"] = own_allocations
        result["unpooled"] = [row for row in result["unpooled"] if row["restaurant_id"] == user.id]
        return result
    except (KeyError, ValueError) as exc:
        raise HTTPException(422, "Open requirements could not be validated for pooling.") from exc
    except RuntimeError as exc:
        raise HTTPException(503, "Model 2 is unavailable. Check model status and reload the registered implementation.") from exc


@app.post("/api/ai/order-pooling/confirm")
def confirm_cooperative_pool(payload: PoolDealJoin,
                             radius_km: float = Query(default=5.0, gt=0, le=500),
                             min_restaurants: int = Query(default=2, ge=2, le=100),
                             user: User = Depends(require_role("restaurant")),
                             db: Session = Depends(get_db)):
    """Collect each restaurant's consent; submit shared supplier orders only when all opt in."""
    try:
        pooled, requirements, requirement_map = _live_pooling_result(db, radius_km, min_restaurants)
        group = next((item for item in pooled["groups"] if item["group_id"] == payload.group_id), None)
        if not group:
            raise HTTPException(409, "This pool changed. Refresh pooling results and review it again.")
        rows = [row for row in pooled["allocations"] if row["group_id"] == payload.group_id]
        if not any(row["restaurant_id"] == user.id for row in rows):
            raise HTTPException(404, "This account is not a participant in that pool")
        recommendations = _supplier_recommendations([group], rows, requirements, requirement_map, db)[0]["candidates"]
        candidate = next((item for item in recommendations if item["listing_id"] == payload.listing_id), None)
        if not candidate:
            raise HTTPException(409, "That supplier is no longer feasible for this pooled quantity. Refresh and try again.")

        requirement_ids = sorted(row["requirement_id"] for row in rows)
        locked_current = list(db.scalars(select(Requirement).where(
            Requirement.id.in_(requirement_ids)).order_by(Requirement.id).with_for_update()))
        if len(locked_current) != len(requirement_ids) or any(req.status != "open" for req in locked_current):
            raise HTTPException(409, "A requirement changed before the pool could be confirmed. Refresh and review it again.")
        fingerprint = hashlib.sha256((",".join(map(str, requirement_ids)) + f":{payload.listing_id}").encode()).hexdigest()
        for pending in db.scalars(select(CooperativePoolDeal).where(
                CooperativePoolDeal.status == "awaiting_restaurants").with_for_update()):
            if pending.fingerprint == fingerprint:
                continue
            pending_ids = {item["requirement_id"] for item in json.loads(pending.requirements_json)}
            if pending_ids.intersection(requirement_ids):
                raise HTTPException(409, "These requirements already have another supplier deal awaiting confirmation.")
        deal = db.scalar(select(CooperativePoolDeal).where(
            CooperativePoolDeal.fingerprint == fingerprint).with_for_update())
        participant_ids = sorted({row["restaurant_id"] for row in rows})
        requirement_snapshot = [{"requirement_id": row["requirement_id"], "restaurant_id": row["restaurant_id"],
                                 "quantity": row["quantity"]} for row in rows]
        if deal is None:
            deal = CooperativePoolDeal(
                fingerprint=fingerprint, source_group_id=payload.group_id,
                supplier_id=candidate["supplier_id"], listing_id=candidate["listing_id"],
                ingredient=group["ingredient"], unit=group["unit"],
                delivery_date=date.fromisoformat(group["delivery_date"]),
                pooled_quantity=group["total_pooled_quantity"],
                discount_percent=candidate["discount_percent"], unit_price=candidate["discounted_unit_price"],
                participant_ids_json=json.dumps(participant_ids), accepted_ids_json="[]",
                requirements_json=json.dumps(requirement_snapshot), order_ids_json="[]",
                status="awaiting_restaurants")
            db.add(deal); db.flush()
        if deal.status != "awaiting_restaurants":
            return {"deal_id": deal.id, "status": deal.status, "message": "This pooled order was already submitted."}
        if deal.listing_id != candidate["listing_id"] or deal.fingerprint != fingerprint:
            raise HTTPException(409, "This pooled offer has changed. Refresh and review it again.")
        accepted_ids = set(json.loads(deal.accepted_ids_json or "[]"))
        accepted_ids.add(user.id)
        deal.accepted_ids_json = json.dumps(sorted(accepted_ids))
        participant_set = set(json.loads(deal.participant_ids_json))
        created_orders = []
        if accepted_ids >= participant_set:
            listing = db.scalar(select(Listing).where(Listing.id == deal.listing_id).with_for_update())
            if not listing or not listing.active or listing.stock < deal.pooled_quantity:
                raise HTTPException(409, "Supplier stock changed before all restaurants confirmed this pool.")
            if (candidate["discounted_unit_price"] != deal.unit_price or
                    candidate["discount_percent"] != deal.discount_percent):
                raise HTTPException(409, "Supplier pricing changed while restaurants were confirming; refresh and review the pool again.")
            snapshot = json.loads(deal.requirements_json)
            locked_requirements = {}
            for item in snapshot:
                req = db.scalar(select(Requirement).where(
                    Requirement.id == item["requirement_id"],
                    Requirement.restaurant_id == item["restaurant_id"]).with_for_update())
                if not req or req.status != "open":
                    raise HTTPException(409, "A requirement changed before the pool completed. Refresh pooling results.")
                locked_requirements[req.id] = req
            for item in snapshot:
                req = locked_requirements[item["requirement_id"]]
                order = ProcurementOrder(requirement_id=req.id, listing_id=listing.id,
                    restaurant_id=req.restaurant_id, supplier_id=listing.supplier_id,
                    quantity=req.quantity, unit_price=deal.unit_price)
                req.status = "procurement_pending"
                db.add(order); created_orders.append(order)
            db.flush()
            deal.order_ids_json = json.dumps([order.id for order in created_orders])
            deal.status = "sent_to_supplier"
        db.commit()
        own_orders = [order_view(order) for order in created_orders if order.restaurant_id == user.id]
        return {"deal_id": deal.id, "status": deal.status,
                "accepted_restaurants": len(accepted_ids), "required_restaurants": len(participant_set),
                "orders_created": len(created_orders), "your_orders": own_orders,
                "message": "Pooled offer submitted to the supplier." if deal.status == "sent_to_supplier"
                    else "Your participation is recorded; waiting for the other restaurants to confirm."}
    except HTTPException:
        db.rollback()
        raise
    except (KeyError, ValueError, RuntimeError) as exc:
        db.rollback()
        raise HTTPException(422, "The cooperative pool could not be confirmed. Refresh the pool and try again.") from exc


@app.get("/api/ai/order-pooling/deals")
def list_my_cooperative_deals(user: User = Depends(require_role("restaurant")), db: Session = Depends(get_db)):
    deals = db.scalars(select(CooperativePoolDeal).where(
        CooperativePoolDeal.status.in_({"awaiting_restaurants", "accepted"}))
        .order_by(CooperativePoolDeal.created_at.desc()).limit(100))
    result = []
    for deal in deals:
        participants = json.loads(deal.participant_ids_json)
        if user.id not in participants:
            continue
        accepted = json.loads(deal.accepted_ids_json or "[]")
        own_requirements = [item["requirement_id"] for item in json.loads(deal.requirements_json)
                            if item["restaurant_id"] == user.id]
        result.append({"deal_id": deal.id, "group_id": deal.source_group_id, "ingredient": deal.ingredient,
                       "unit": deal.unit, "delivery_date": deal.delivery_date.isoformat(),
                       "pooled_quantity": deal.pooled_quantity, "status": deal.status,
                       "listing_id": deal.listing_id, "supplier": deal.supplier.business_name,
                       "discount_percent": deal.discount_percent, "discounted_unit_price": deal.unit_price,
                       "accepted_restaurants": len(accepted), "required_restaurants": len(participants),
                       "your_requirement_ids": own_requirements, "you_confirmed": user.id in accepted})
    return result


@app.delete("/api/ai/order-pooling/deals/{deal_id}/participation", status_code=204)
def withdraw_cooperative_participation(deal_id: int, user: User = Depends(require_role("restaurant")),
                                       db: Session = Depends(get_db)):
    deal = db.scalar(select(CooperativePoolDeal).where(
        CooperativePoolDeal.id == deal_id).with_for_update())
    if not deal or user.id not in json.loads(deal.participant_ids_json):
        raise HTTPException(404, "Cooperative deal not found")
    if deal.status != "awaiting_restaurants":
        raise HTTPException(409, "This pooled order has already been sent to the supplier")
    accepted = set(json.loads(deal.accepted_ids_json or "[]"))
    accepted.discard(user.id)
    if accepted:
        deal.accepted_ids_json = json.dumps(sorted(accepted))
    else:
        db.delete(deal)
    db.commit()


@app.post("/api/ai/order-pooling/deals/{deal_id}/cancel")
def cancel_cooperative_pool(deal_id: int, user: User = Depends(require_role("restaurant")),
                           db: Session = Depends(get_db)):
    deal = db.scalar(select(CooperativePoolDeal).where(
        CooperativePoolDeal.id == deal_id).with_for_update())
    if not deal or user.id not in json.loads(deal.participant_ids_json):
        raise HTTPException(404, "Cooperative deal not found")
    if deal.status != "accepted":
        raise HTTPException(409, "Only a supplier-accepted pool can be cancelled as a group")
    order_ids = json.loads(deal.order_ids_json or "[]")
    orders = list(db.scalars(select(ProcurementOrder).where(
        ProcurementOrder.id.in_(order_ids)).order_by(ProcurementOrder.id).with_for_update()))
    if not orders or len(orders) != len(order_ids) or any(
            order.status != "accepted" or order.delivery_status != "not_started" for order in orders):
        raise HTTPException(409, "Delivery has started; this pool can no longer be cancelled")
    restored = db.execute(update(Listing).where(Listing.id == deal.listing_id)
                          .values(stock=Listing.stock + deal.pooled_quantity))
    if restored.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "Supplier listing is unavailable; contact the supplier to resolve this cancellation")
    for order in orders:
        order.status = "cancelled"
        order.requirement.status = "open"
    deal.status = "cancelled"
    db.commit()
    return {"deal_id": deal.id, "status": deal.status, "cancelled_orders": len(orders),
            "message": "The complete cooperative pool was cancelled and reserved stock was restored."}


@app.get("/api/ai/order-pooling/supplier-deals")
def list_supplier_cooperative_deals(user: User = Depends(require_role("supplier")), db: Session = Depends(get_db)):
    deals = db.scalars(select(CooperativePoolDeal).where(
        CooperativePoolDeal.supplier_id == user.id,
        CooperativePoolDeal.status == "sent_to_supplier").order_by(CooperativePoolDeal.created_at.desc()).limit(100))
    result = []
    for deal in deals:
        order_ids = json.loads(deal.order_ids_json or "[]")
        orders = list(db.scalars(select(ProcurementOrder).where(
            ProcurementOrder.id.in_(order_ids), ProcurementOrder.supplier_id == user.id).order_by(ProcurementOrder.id)))
        result.append({"deal_id": deal.id, "ingredient": deal.ingredient, "unit": deal.unit,
                       "delivery_date": deal.delivery_date.isoformat(), "pooled_quantity": deal.pooled_quantity,
                       "discount_percent": deal.discount_percent, "unit_price": deal.unit_price,
                       "orders": [order_view(order) for order in orders]})
    return result


@app.post("/api/ai/order-pooling/supplier-deals/{deal_id}/accept")
def accept_supplier_cooperative_deal(deal_id: int, user: User = Depends(require_role("supplier")),
                                    db: Session = Depends(get_db)):
    deal = db.scalar(select(CooperativePoolDeal).where(
        CooperativePoolDeal.id == deal_id, CooperativePoolDeal.supplier_id == user.id).with_for_update())
    if not deal:
        raise HTTPException(404, "Cooperative supplier deal not found")
    if deal.status != "sent_to_supplier":
        raise HTTPException(409, "This cooperative deal is no longer awaiting supplier acceptance")
    order_ids = json.loads(deal.order_ids_json or "[]")
    orders = list(db.scalars(select(ProcurementOrder).where(
        ProcurementOrder.id.in_(order_ids), ProcurementOrder.supplier_id == user.id)
        .order_by(ProcurementOrder.id).with_for_update()))
    if not orders or len(orders) != len(order_ids) or any(order.status != "pending_supplier" for order in orders):
        raise HTTPException(409, "The pooled orders changed and cannot be accepted together")
    listing = db.scalar(select(Listing).where(Listing.id == deal.listing_id,
        Listing.supplier_id == user.id).with_for_update())
    if not listing or not listing.active:
        raise HTTPException(409, "The supplier listing is no longer available")
    expected_price = round(listing.price * (1 - deal.discount_percent / 100), 4)
    tier = listing.volume_discount
    if (expected_price != deal.unit_price or
        (deal.discount_percent > 0 and (not tier or tier.discount_percent != deal.discount_percent or
                                        deal.pooled_quantity < tier.min_pooled_quantity))):
        raise HTTPException(409, "The supplier price break changed; the restaurants need to review a new pool offer")
    reserved = db.execute(update(Listing).where(
        Listing.id == listing.id, Listing.active.is_(True), Listing.stock >= deal.pooled_quantity,
        Listing.moq <= deal.pooled_quantity,
        or_(Listing.delivery_capacity.is_(None), Listing.delivery_capacity >= deal.pooled_quantity),
    ).values(stock=Listing.stock - deal.pooled_quantity))
    if reserved.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "Available stock or delivery capacity no longer covers the complete pool")
    for order in orders:
        order.status = "accepted"
    deal.status = "accepted"
    db.commit()
    return {"deal_id": deal.id, "status": deal.status, "accepted_orders": len(orders),
            "pooled_quantity": deal.pooled_quantity, "discount_percent": deal.discount_percent}


@app.post("/api/ai/order-pooling/supplier-deals/{deal_id}/reject")
def reject_supplier_cooperative_deal(deal_id: int, user: User = Depends(require_role("supplier")),
                                     db: Session = Depends(get_db)):
    deal = db.scalar(select(CooperativePoolDeal).where(
        CooperativePoolDeal.id == deal_id, CooperativePoolDeal.supplier_id == user.id).with_for_update())
    if not deal:
        raise HTTPException(404, "Cooperative supplier deal not found")
    if deal.status != "sent_to_supplier":
        raise HTTPException(409, "This cooperative deal is no longer awaiting supplier acceptance")
    order_ids = json.loads(deal.order_ids_json or "[]")
    orders = list(db.scalars(select(ProcurementOrder).where(
        ProcurementOrder.id.in_(order_ids), ProcurementOrder.supplier_id == user.id)
        .order_by(ProcurementOrder.id).with_for_update()))
    if not orders or len(orders) != len(order_ids) or any(order.status != "pending_supplier" for order in orders):
        raise HTTPException(409, "The pooled orders changed and cannot be rejected together")
    for order in orders:
        order.status = "rejected"
        order.requirement.status = "open"
    deal.status = "rejected"
    db.commit()
    return {"deal_id": deal.id, "status": deal.status, "rejected_orders": len(orders)}


@app.post("/api/ai/forecast")
def forecast(payload: dict, user: User = Depends(require_role("restaurant"))):
    try:
        checked = ForecastInput.model_validate(payload)
        return registry.predict("demand_forecasting", checked.model_dump())
    except KeyError as exc: raise HTTPException(404, str(exc))
    except ValueError as exc: raise HTTPException(422, str(exc))
    except RuntimeError as exc: raise HTTPException(503, str(exc))


@app.get("/api/ai/sales")
def get_sales(user: User = Depends(require_role("restaurant")), db: Session = Depends(get_db)):
    return list(db.scalars(select(SalesObservation).where(SalesObservation.restaurant_id == user.id).order_by(SalesObservation.sales_date.desc())))


@app.post("/api/ai/sales", status_code=201)
def record_sales(payload: SalesObservationCreate, user: User = Depends(require_role("restaurant")), db: Session = Depends(get_db)):
    if payload.sales_date > date.today():
        raise HTTPException(422, "Sales date cannot be in the future")
    exists = db.scalar(select(SalesObservation).where(
        SalesObservation.restaurant_id == user.id, SalesObservation.outlet_code == payload.outlet_code,
        SalesObservation.product_id == payload.product_id, SalesObservation.sales_date == payload.sales_date))
    if exists:
        raise HTTPException(409, "Sales for this outlet, product and date are already recorded")
    values = payload.model_dump(); values["product_id"] = str(values["product_id"])
    row = SalesObservation(**values, restaurant_id=user.id)
    db.add(row); db.commit(); db.refresh(row)
    return row


@app.get("/api/ai/recipes")
def get_recipes(user: User = Depends(require_role("restaurant")), db: Session = Depends(get_db)):
    return list(db.scalars(select(RecipeIngredient).where(RecipeIngredient.restaurant_id == user.id).order_by(RecipeIngredient.product_id, RecipeIngredient.ingredient)))


@app.post("/api/ai/recipes", status_code=201)
def record_recipe(payload: RecipeIngredientCreate, user: User = Depends(require_role("restaurant")), db: Session = Depends(get_db)):
    # A restaurant can attest to its own recipe; unverified rows are excluded from calculations.
    values = payload.model_dump(); values["product_id"] = str(values["product_id"])
    row = RecipeIngredient(**values, restaurant_id=user.id)
    db.add(row)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(409, "This product/ingredient/unit recipe line already exists")
    db.refresh(row)
    return row


@app.get("/api/ai/inventory")
def get_inventory(user: User = Depends(require_role("restaurant")), db: Session = Depends(get_db)):
    return list(db.scalars(select(RestaurantInventory).where(RestaurantInventory.restaurant_id == user.id).order_by(RestaurantInventory.ingredient)))


@app.put("/api/ai/inventory")
def set_inventory(payload: RestaurantInventoryCreate, user: User = Depends(require_role("restaurant")), db: Session = Depends(get_db)):
    row = db.scalar(select(RestaurantInventory).where(
        RestaurantInventory.restaurant_id == user.id,
        RestaurantInventory.ingredient.ilike(payload.ingredient.strip()),
        RestaurantInventory.unit.ilike(payload.unit.strip())))
    if payload.reserved_stock > payload.current_stock:
        raise HTTPException(422, "Reserved stock cannot exceed current stock")
    if row is None:
        row = RestaurantInventory(**payload.model_dump(), restaurant_id=user.id); db.add(row)
    else:
        for key, value in payload.model_dump().items(): setattr(row, key, value)
    db.commit(); db.refresh(row)
    return row


@app.post("/api/ai/ingredient-forecast")
def ingredient_forecast(user: User = Depends(require_role("restaurant")), db: Session = Depends(get_db)):
    if registry.status() and next((m["status"] for m in registry.status() if m["name"] == "demand_forecasting"), None) != "Available":
        raise HTTPException(503, "Product demand model is unavailable. Check model status and load the registered artifact.")
    recipes = list(db.scalars(select(RecipeIngredient).where(RecipeIngredient.restaurant_id == user.id)))
    verified = [r for r in recipes if r.verified]
    warnings: list[str] = ["Model 1 evaluation ended on 2025-09-30; forecasts beyond that evaluated period have unverified accuracy."]
    if not recipes:
        warnings.append("No recipe/BOM mappings are recorded for this restaurant.")
    elif not verified:
        warnings.append("No recipe/BOM mappings have been verified; ingredient calculations are unavailable.")
    if any(not r.verified for r in recipes):
        warnings.append("Unverified recipe mappings were excluded.")

    observations = list(db.scalars(select(SalesObservation).where(SalesObservation.restaurant_id == user.id).order_by(SalesObservation.sales_date)))
    by_product: dict[tuple[str, str], list[SalesObservation]] = {}
    for row in observations:
        by_product.setdefault((row.outlet_code, row.product_id), []).append(row)
    product_predictions: dict[tuple[str, str], list[dict]] = {}
    for key in sorted({(r.outlet_code, r.product_id) for r in observations}):
        try:
            int(key[1])
        except ValueError:
            warnings.append(f"Product {key[1]} at outlet {key[0]} excluded: the saved Model 1 artifact expects a numeric ProductId.")
            continue
        try:
            pred, reason = recursive_product_forecast(key[0], key[1], by_product[key], lambda f: registry.predict("demand_forecasting", f)["predictions"][0]["Units_Sold"])
        except RuntimeError as exc:
            raise HTTPException(503, f"Product demand model is unavailable: {exc}") from exc
        except ValueError as exc:
            raise HTTPException(422, f"Product demand model could not process the recorded data: {exc}") from exc
        if reason:
            warnings.append(f"Product {key[1]} at outlet {key[0]} excluded: {reason}.")
        else:
            product_predictions[key] = pred
    if not observations:
        warnings.append("No historical product sales are recorded.")

    demand: dict[str, dict] = {}
    for recipe in verified:
        product_keys = [k for k in product_predictions if k[1] == recipe.product_id]
        if not product_keys:
            if not any(f"Product {recipe.product_id} " in w for w in warnings):
                warnings.append(f"Product {recipe.product_id} has a verified recipe but no usable 14-day sales history.")
            continue
        key = recipe.ingredient.casefold()
        item = demand.setdefault(key, {"ingredient": recipe.ingredient, "unit": recipe.unit, "daily_demand": {}, "total_demand": 0.0})
        for predictions in (product_predictions[k] for k in product_keys):
            for day in predictions:
                quantity = day["units_sold"] * recipe.quantity_per_serving
                daykey = day["date"]
                prior = item["daily_demand"].get(daykey, 0.0)
                if item["daily_demand"] and item["unit"] != recipe.unit:
                    quantity = convert_quantity(quantity, recipe.unit, item["unit"])
                    if quantity is None:
                        warnings.append(f"Incompatible units for {recipe.ingredient}; recipe line for product {recipe.product_id} was excluded.")
                        continue
                item["daily_demand"][daykey] = prior + quantity
                item["total_demand"] += quantity

    inventory = list(db.scalars(select(RestaurantInventory).where(RestaurantInventory.restaurant_id == user.id)))
    orders = list(db.scalars(select(ProcurementOrder).where(
        ProcurementOrder.restaurant_id == user.id,
        ProcurementOrder.status.in_(["accepted", "preparing", "dispatched"]))))
    requirements = {r.id: r for r in db.scalars(select(Requirement).where(Requirement.restaurant_id == user.id))}
    result = []
    for item in demand.values():
        stock_rows = [x for x in inventory if x.ingredient.casefold() == item["ingredient"].casefold()]
        stock = 0.0
        if stock_rows:
            for row in stock_rows:
                converted = convert_quantity(row.current_stock, row.unit, item["unit"])
                reserved = convert_quantity(row.reserved_stock, row.unit, item["unit"])
                safety = convert_quantity(row.safety_stock, row.unit, item["unit"])
                if converted is None or reserved is None or safety is None:
                    warnings.append(f"Inventory unit for {item['ingredient']} is incompatible; purchase suggestion omitted.")
                    stock_rows = []; break
                stock += converted - reserved
                item["safety_stock"] = item.get("safety_stock", 0.0) + safety
        incoming = 0.0
        for order in orders:
            req = requirements.get(order.requirement_id)
            if req and req.ingredient.casefold() == item["ingredient"].casefold():
                converted = convert_quantity(order.quantity, req.unit, item["unit"])
                if converted is not None: incoming += converted
        item["usable_stock"] = stock if stock_rows else None
        item["confirmed_incoming"] = incoming
        item["safety_stock"] = item.get("safety_stock", 0.0) if stock_rows else 0.0
        item["suggested_purchase"] = max(0.0, item["total_demand"] + item["safety_stock"] - stock - incoming) if stock_rows else None
        item["daily_demand"] = [{"date": k, "quantity": v} for k, v in sorted(item["daily_demand"].items())]
        result.append(item)
        if not stock_rows:
            warnings.append(f"No compatible restaurant inventory record for {item['ingredient']}; purchase suggestion is unavailable.")
    return {"horizon_days": 7, "method": "recursive Model 1 product-sales forecast × restaurant-verified BOM", "products_forecast": len(product_predictions), "ingredients": result, "warnings": list(dict.fromkeys(warnings)), "policy": {"safety_stock_default": 0, "incoming_orders": "accepted, preparing or dispatched orders only; delivered orders are excluded"}}
