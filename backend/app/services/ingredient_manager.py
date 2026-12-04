from __future__ import annotations

import json
import math
import re
from datetime import date
from typing import Any

from pydantic import ValidationError

from app.models import IngredientAlias, IngredientCatalog
from app.schemas import ListingCreate, RequirementCreate


def normalize_name(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().casefold())


def catalogue_index(db) -> tuple[dict[str, IngredientCatalog], dict[str, list[str]]]:
    standards: dict[str, IngredientCatalog] = {}
    aliases: dict[str, list[str]] = {}
    for item in db.query(IngredientCatalog).filter(IngredientCatalog.verified.is_(True)).all():
        standards[item.normalized_name] = item
        for alias in db.query(IngredientAlias).filter(IngredientAlias.ingredient_id == item.id, IngredientAlias.verified.is_(True)).all():
            aliases[alias.normalized_alias] = [item.normalized_name, item.standard_name]
    return standards, aliases


def canonical_key(name: str, standards: dict[str, IngredientCatalog], aliases: dict[str, list[str]]) -> str:
    normalized = normalize_name(name)
    if normalized in standards:
        return normalized
    return aliases.get(normalized, [normalized])[0]


def validate_row(raw: dict[str, Any], role: str, standards, aliases) -> tuple[dict[str, Any] | None, list[str]]:
    errors: list[str] = []
    raw = dict(raw)
    allowed = ({"ingredient", "quantity", "unit", "delivery_date", "budget"} if role == "restaurant" else
               {"ingredient", "stock", "unit", "price", "moq", "lead_time_days", "delivery_capacity"})
    unexpected = set(raw) - allowed
    if unexpected:
        return None, [f"Unexpected fields: {', '.join(sorted(str(x) for x in unexpected))}."]
    for field in ("ingredient", "unit"):
        if isinstance(raw.get(field), str):
            raw[field] = raw[field].strip()
    if role == "restaurant" and raw.get("budget") == "":
        raw["budget"] = None
    if role == "supplier":
        if raw.get("delivery_capacity") in ("", None): raw["delivery_capacity"] = None
        if raw.get("moq") in ("", None): raw["moq"] = 0
        if raw.get("lead_time_days") in ("", None): raw["lead_time_days"] = 1
    try:
        if role == "restaurant":
            value = RequirementCreate.model_validate(raw)
            if value.delivery_date < date.today():
                errors.append("Required date must be today or later.")
            if value.budget is not None and not float(value.budget).is_integer():
                errors.append("Budget must be a whole number of rupees.")
            item = standards.get(canonical_key(value.ingredient, standards, aliases))
            if item:
                units = json.loads(item.compatible_units)
                if value.unit.casefold() not in {unit.casefold() for unit in units}:
                    errors.append(f"Incompatible unit for {item.standard_name}; use {', '.join(units)}.")
                value.ingredient = item.standard_name
            cleaned = value.model_dump()
        elif role == "supplier":
            value = ListingCreate.model_validate(raw)
            if value.moq > value.stock:
                errors.append("Minimum order quantity cannot exceed available stock.")
            if value.delivery_capacity is not None and value.delivery_capacity < value.moq:
                errors.append("Delivery capacity cannot be below the minimum order quantity.")
            item = standards.get(canonical_key(value.ingredient, standards, aliases))
            if item:
                units = json.loads(item.compatible_units)
                if value.unit.casefold() not in {unit.casefold() for unit in units}:
                    errors.append(f"Incompatible unit for {item.standard_name}; use {', '.join(units)}.")
                value.ingredient = item.standard_name
            cleaned = value.model_dump()
            # Bulk import/bulk-add flows don't edit supplier price-break settings.
            cleaned.pop("pool_discount_min_quantity", None)
            cleaned.pop("pool_discount_percent", None)
        else:
            return None, ["Unsupported account role."]
        numeric = [v for v in cleaned.values() if isinstance(v, float)]
        if any(not math.isfinite(v) for v in numeric):
            errors.append("Numeric values must be finite.")
        return (None if errors else cleaned), errors
    except ValidationError as exc:
        for err in exc.errors():
            field = ".".join(str(part) for part in err.get("loc", ())) or "row"
            errors.append(f"{field}: {err['msg']}")
        return None, errors


def find_duplicate(cleaned: dict[str, Any], role: str, existing: list[Any], standards, aliases, earlier: dict[tuple[str, str], int]) -> int | str | None:
    unit = cleaned["unit"].casefold()
    key = (canonical_key(cleaned["ingredient"], standards, aliases), unit)
    if key in earlier:
        return "an earlier row in this batch"
    for record in existing:
        name = record.get("ingredient") if isinstance(record, dict) else record.ingredient
        record_unit = record.get("unit") if isinstance(record, dict) else record.unit
        record_key = (canonical_key(name, standards, aliases), record_unit.casefold())
        if record_key == key:
            return record.get("id") if isinstance(record, dict) else record.id
    earlier[key] = 1
    return None

