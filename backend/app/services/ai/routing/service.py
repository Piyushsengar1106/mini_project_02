from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR
from pathlib import Path
from typing import Any

import httpx

from app.config import settings


class RouteOptimizationError(RuntimeError):
    """A sanitized routing error that never includes credentials or request payloads."""


MASS_UNITS_TO_KG = {
    "kg": Decimal("1"), "kgs": Decimal("1"), "kilogram": Decimal("1"), "kilograms": Decimal("1"),
    "g": Decimal("0.001"), "gm": Decimal("0.001"), "gms": Decimal("0.001"), "gram": Decimal("0.001"), "grams": Decimal("0.001"),
    "mg": Decimal("0.000001"), "milligram": Decimal("0.000001"), "milligrams": Decimal("0.000001"),
    "ton": Decimal("1000"), "tonne": Decimal("1000"), "tonnes": Decimal("1000"),
}
VOLUME_UNITS_TO_LITERS = {
    "l": Decimal("1"), "lt": Decimal("1"), "liter": Decimal("1"), "liters": Decimal("1"), "litre": Decimal("1"), "litres": Decimal("1"),
    "ml": Decimal("0.001"), "milliliter": Decimal("0.001"), "milliliters": Decimal("0.001"), "millilitre": Decimal("0.001"), "millilitres": Decimal("0.001"),
}


def _scaled(value: Any, factor: Decimal, rounding) -> int:
    try:
        number = Decimal(str(value)) * factor
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("Delivery quantity or vehicle capacity is invalid") from exc
    if not number.is_finite() or number < 0:
        raise ValueError("Delivery quantity or vehicle capacity is invalid")
    return int(number.to_integral_value(rounding=rounding))


def order_delivery_amount(quantity: Any, unit: str) -> list[int] | None:
    """Return VROOM's [milligram, microliter] delivery dimensions for known units."""
    key = " ".join(str(unit).casefold().strip().split())
    if key in MASS_UNITS_TO_KG:
        return [_scaled(quantity, MASS_UNITS_TO_KG[key] * Decimal("1000000"), ROUND_CEILING), 0]
    if key in VOLUME_UNITS_TO_LITERS:
        return [0, _scaled(quantity, VOLUME_UNITS_TO_LITERS[key] * Decimal("1000000"), ROUND_CEILING)]
    return None


def vehicle_capacity(vehicle: Any) -> list[int]:
    """Convert configured kg/liter capacities to conservative integer VROOM units."""
    return [
        _scaled(vehicle.capacity_weight_kg, Decimal("1000000"), ROUND_FLOOR),
        _scaled(vehicle.capacity_volume_liters, Decimal("1000000"), ROUND_FLOOR),
    ]


class RoutingAdapter:
    """Registry adapter for hosted VROOM with OpenRouteService road costs."""

    def load(self, path: str) -> "RoutingAdapter":
        if not Path(path).is_dir():
            raise FileNotFoundError("The Model 3 route integration directory is missing")
        if not settings.ors_api_key.strip():
            raise RuntimeError("ORS_API_KEY is not configured on the backend")
        if not settings.ors_vroom_url.startswith("https://"):
            raise RuntimeError("ORS_VROOM_URL must use HTTPS")
        return self

    def health_check(self, model: "RoutingAdapter") -> bool:
        return model is self and bool(settings.ors_api_key.strip()) and settings.ors_vroom_url.startswith("https://")

    def predict(self, model: "RoutingAdapter", payload: dict[str, Any]) -> dict[str, Any]:
        if model is not self:
            raise RouteOptimizationError("Model 3 routing adapter is not ready")
        if not payload.get("vehicles") or not payload.get("jobs"):
            raise ValueError("At least one vehicle and one delivery job are required")
        payload = {**payload, "options": {**payload.get("options", {}), "g": True}}
        try:
            response = httpx.post(
                settings.ors_vroom_url,
                json=payload,
                headers={"Authorization": settings.ors_api_key.strip(), "Content-Type": "application/json"},
                timeout=httpx.Timeout(35.0, connect=8.0),
            )
            if response.is_error:
                # Do not forward the provider body or request headers.
                raise RouteOptimizationError(f"OpenRouteService VROOM request failed (HTTP {response.status_code})")
            result = response.json()
        except httpx.TimeoutException as exc:
            raise RouteOptimizationError("OpenRouteService VROOM request timed out") from exc
        except httpx.RequestError as exc:
            raise RouteOptimizationError("OpenRouteService VROOM could not be reached") from exc
        except ValueError as exc:
            raise RouteOptimizationError("OpenRouteService VROOM returned an invalid response") from exc
        if not isinstance(result, dict) or not isinstance(result.get("routes"), list) or not isinstance(result.get("unassigned"), list):
            raise RouteOptimizationError("OpenRouteService VROOM returned an unexpected response structure")
        return {"routes": result.get("routes", []), "unassigned": result.get("unassigned", [])}


def optimize_route(payload: dict[str, Any]) -> dict[str, Any]:
    """Compatibility helper; application calls use the loaded registry instance."""
    adapter = RoutingAdapter()
    return adapter.predict(adapter, payload)
