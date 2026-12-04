from pathlib import Path
from typing import Any

from app.services.ai.base_model import ModelAdapter
from app.services.ai.pooling.location_based import PoolingInput, PoolingOutput, pool_orders


class PoolingAdapter(ModelAdapter):
    """Adapter for location-based cooperative pooling; no serialized model is used."""

    REQUIRED_REFERENCE_FILES = (
        "clustering/restaurant_clusters.csv",
        "pooling/cluster_pooled_orders.csv",
        "pooling/restaurant_wise_allocations.csv",
    )

    def load(self, path: str) -> dict[str, str]:
        model_dir = Path(path).expanduser().resolve()
        if not model_dir.is_dir():
            raise FileNotFoundError("Model 2 reference directory was not found")
        missing = [name for name in self.REQUIRED_REFERENCE_FILES if not (model_dir / name).is_file()]
        if missing:
            raise FileNotFoundError("Model 2 reference CSV files are incomplete")
        return {"reference_dir": str(model_dir)}

    def health_check(self, model: Any) -> bool:
        if not isinstance(model, dict) or not Path(model.get("reference_dir", "")).is_dir():
            raise RuntimeError("Model 2 reference data is not available")
        sample = PoolingInput.model_validate({
            "radius_km": 1,
            "min_restaurants": 2,
            "requirements": [
                {"requirement_id": 1, "restaurant_id": 1, "ingredient": "Milk", "quantity": 2,
                 "unit": "L", "delivery_date": "2030-01-01", "latitude": 19.0, "longitude": 72.0},
                {"requirement_id": 2, "restaurant_id": 2, "ingredient": "Milk", "quantity": 3,
                 "unit": "L", "delivery_date": "2030-01-01", "latitude": 19.001, "longitude": 72.001},
            ],
        })
        result = pool_orders(sample)
        if len(result.groups) != 1 or result.groups[0]["total_pooled_quantity"] != 5:
            raise RuntimeError("Model 2 DBSCAN and allocation health check failed")
        if len(result.allocations) != 2:
            raise RuntimeError("Model 2 allocation health check failed")
        return True

    def predict(self, model: Any, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(model, dict) or not model.get("reference_dir"):
            raise RuntimeError("Model 2 is not loaded")
        checked = PoolingInput.model_validate(payload)
        result: PoolingOutput = pool_orders(checked)
        return result.model_dump(mode="json")
