from __future__ import annotations

import math
from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sklearn.cluster import DBSCAN


EARTH_RADIUS_KM = 6371.0088
MAX_REQUIREMENTS = 10_000


class PoolingRequirement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requirement_id: int = Field(gt=0)
    restaurant_id: int = Field(gt=0)
    ingredient: str = Field(min_length=1, max_length=160)
    quantity: float = Field(gt=0, allow_inf_nan=False)
    unit: str = Field(min_length=1, max_length=32)
    delivery_date: date
    latitude: float | None = Field(default=None, ge=-90, le=90, allow_inf_nan=False)
    longitude: float | None = Field(default=None, ge=-180, le=180, allow_inf_nan=False)

    @field_validator("ingredient", "unit")
    @classmethod
    def trim_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value

    @model_validator(mode="after")
    def coordinates_are_paired(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be provided together")
        return self


class PoolingInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requirements: list[PoolingRequirement] = Field(min_length=1, max_length=MAX_REQUIREMENTS)
    radius_km: float = Field(default=5.0, gt=0, le=500, allow_inf_nan=False)
    min_restaurants: int = Field(default=2, ge=2, le=100)


class PoolingOutput(BaseModel):
    groups: list[dict[str, Any]]
    allocations: list[dict[str, Any]]
    unpooled: list[dict[str, Any]]


def pool_orders(payload: PoolingInput) -> PoolingOutput:
    """Cluster restaurants by geographic proximity and pool matching requests.

    DBSCAN consumes [latitude, longitude] in radians using Haversine distance.
    Pooling keeps verified ingredient identity, unit, and delivery date aligned;
    quantities are never converted or merged across different units.
    """
    requirements = payload.requirements
    by_restaurant: dict[int, tuple[float, float]] = {}
    unpooled: list[dict[str, Any]] = []
    for requirement in requirements:
        if requirement.latitude is None or requirement.longitude is None:
            unpooled.append(_unpooled(requirement, "Restaurant location is missing."))
            continue
        coordinates = (requirement.latitude, requirement.longitude)
        prior = by_restaurant.get(requirement.restaurant_id)
        if prior is not None and prior != coordinates:
            raise ValueError("A restaurant has inconsistent coordinates across its requirements")
        by_restaurant[requirement.restaurant_id] = coordinates

    clusters: dict[int, int] = {}
    if len(by_restaurant) >= payload.min_restaurants:
        restaurant_ids = sorted(by_restaurant)
        radians = [[math.radians(v) for v in by_restaurant[restaurant_id]] for restaurant_id in restaurant_ids]
        labels = DBSCAN(
            eps=payload.radius_km / EARTH_RADIUS_KM,
            min_samples=payload.min_restaurants,
            metric="haversine",
            algorithm="ball_tree",
        ).fit_predict(radians)
        clusters = {restaurant_id: int(label) for restaurant_id, label in zip(restaurant_ids, labels)}

    candidates: dict[tuple[int, str, str, date], list[PoolingRequirement]] = {}
    for requirement in requirements:
        if requirement.latitude is None or requirement.longitude is None:
            continue
        cluster_id = clusters.get(requirement.restaurant_id, -1)
        if cluster_id < 0:
            unpooled.append(_unpooled(requirement, "Restaurant is not part of a location cluster."))
            continue
        key = (cluster_id, _ingredient_key(requirement.ingredient), requirement.unit.casefold(), requirement.delivery_date)
        candidates.setdefault(key, []).append(requirement)

    groups: list[dict[str, Any]] = []
    allocations: list[dict[str, Any]] = []
    ordered = sorted(candidates.items(), key=lambda pair: pair[0])
    for index, (key, rows) in enumerate(ordered, start=1):
        cluster_id, ingredient_key, unit_key, delivery_date = key
        participants = sorted({row.restaurant_id for row in rows})
        if len(participants) < payload.min_restaurants:
            unpooled.extend(_unpooled(row, "Matching demand from enough restaurants was not found in this location cluster.") for row in rows)
            continue
        group_id = f"cluster-{cluster_id + 1}-group-{index}"
        ingredient = rows[0].ingredient
        total_quantity = sum(row.quantity for row in rows)
        groups.append({
            "group_id": group_id,
            "cluster_id": cluster_id,
            "ingredient": ingredient,
            "normalized_ingredient": ingredient_key,
            "unit": unit_key,
            "delivery_date": delivery_date.isoformat(),
            "total_pooled_quantity": total_quantity,
            "restaurant_count": len(participants),
            "requirement_count": len(rows),
        })
        for row in sorted(rows, key=lambda item: (item.restaurant_id, item.requirement_id)):
            allocations.append({
                "group_id": group_id,
                "requirement_id": row.requirement_id,
                "restaurant_id": row.restaurant_id,
                "ingredient": ingredient,
                "quantity": row.quantity,
                "unit": unit_key,
                "delivery_date": delivery_date.isoformat(),
            })

    return PoolingOutput(groups=groups, allocations=allocations, unpooled=unpooled)


def _ingredient_key(value: str) -> str:
    return " ".join(value.strip().casefold().split())


def _unpooled(requirement: PoolingRequirement, reason: str) -> dict[str, Any]:
    return {"requirement_id": requirement.requirement_id, "restaurant_id": requirement.restaurant_id, "reason": reason}
