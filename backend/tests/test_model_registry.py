from pathlib import Path
import yaml
import pytest
from app.services.ai.model_registry import ModelRegistry


def make_registry(tmp_path, *, exists=False, enabled=True):
    model = tmp_path / "model.joblib"
    if exists: model.write_bytes(b"trusted artifact test fixture")
    config = tmp_path / "registry.yaml"
    config.write_text(yaml.safe_dump({"models": [{"name":"test", "purpose":"test", "model_file":str(model), "version":"1", "enabled":enabled, "adapter":"forecasting", "input_schema":[], "output_schema":[]}]}), encoding="utf-8")
    return ModelRegistry(config)


def test_registry_reports_missing_model(tmp_path):
    assert make_registry(tmp_path).status()[0]["status"] == "Not Installed"


def test_registry_respects_disabled_models(tmp_path):
    registry = make_registry(tmp_path, enabled=False)
    assert registry.status()[0]["status"] == "Disabled"
    assert registry.reload()[0]["status"] == "Disabled"


def test_reload_reports_missing_artifact(tmp_path):
    outcome = make_registry(tmp_path).reload()[0]
    assert outcome["status"] == "Error"
    assert "not found" in outcome["detail"].lower()


def test_registry_paths_are_backend_relative_when_started_elsewhere(tmp_path, monkeypatch):
    from app.services.ai.model_registry import BACKEND_ROOT
    monkeypatch.chdir(tmp_path)
    registry = ModelRegistry("./model_configs/model_registry.yaml")
    assert registry.config_path == BACKEND_ROOT / "model_configs" / "model_registry.yaml"
    artifact = registry.resolve_artifact_path(registry.entries["demand_forecasting"]["model_file"])
    assert artifact == BACKEND_ROOT / "models" / "model_1_demand_forecasting" / "model_1_random_forest.joblib"
    assert artifact.is_file()


def test_missing_model_dependency_is_reported_safely(tmp_path, monkeypatch):
    from app.services.ai.base_model import ModelAdapter
    registry = make_registry(tmp_path, exists=True)

    class MissingDependencyAdapter(ModelAdapter):
        def load(self, path):
            error = ModuleNotFoundError("missing optional module at C:\\private\\machine\\package.py")
            error.name = "sklearn.compat_module"
            raise error
        def predict(self, model, payload):
            raise AssertionError("prediction must not run")

    monkeypatch.setattr(registry, "_adapter", lambda entry: MissingDependencyAdapter())
    result = registry.reload()[0]
    assert result["status"] == "Error"
    assert "dependency" in result["detail"].lower()
    assert "C:\\private" not in result["detail"]


def test_forecasting_adapter_health_check_rejects_incompatible_artifact():
    from app.services.ai.forecasting.service import ForecastingAdapter
    with pytest.raises(RuntimeError, match="predict method"):
        ForecastingAdapter().health_check(object())


def test_registry_surfaces_adapter_health_check_failure(tmp_path, monkeypatch):
    from app.services.ai.base_model import ModelAdapter
    registry = make_registry(tmp_path, exists=True)

    class UnhealthyAdapter(ModelAdapter):
        def load(self, path):
            return object()
        def predict(self, model, payload):
            raise AssertionError("prediction must not run")
        def health_check(self, model):
            return False

    monkeypatch.setattr(registry, "_adapter", lambda entry: UnhealthyAdapter())
    result = registry.reload()[0]
    assert result["status"] == "Error"
    assert "health check failed" in result["detail"].lower()
    assert registry.status()[0]["status"] == "Error"


def test_real_model_registry_reload_and_forecast_inference():
    from app.services.ai.model_registry import BACKEND_ROOT
    registry = ModelRegistry(BACKEND_ROOT / "model_configs" / "model_registry.yaml")
    outcome = registry.reload("demand_forecasting")
    assert outcome[0]["status"] == "Available", outcome[0]
    model = registry._loaded["demand_forecasting"]
    assert list(model.feature_names_in_) == ["Outlet", "ProductId", "Lag_1", "Lag_7", "Rolling_Mean_7", "Rolling_Mean_14", "DayOfWeek", "Month", "DayOfYear"]
    outlet = model.named_steps["preprocess"].named_transformers_["outlet"].categories_[0][0]
    if hasattr(outlet, "item"):
        outlet = outlet.item()
    prediction = registry.predict("demand_forecasting", {"Outlet": outlet, "ProductId": 0, "Lag_1": 1.0, "Lag_7": 1.0, "Rolling_Mean_7": 1.0, "Rolling_Mean_14": 1.0, "DayOfWeek": 0, "Month": 1, "DayOfYear": 1})
    assert len(prediction["predictions"]) == 1
    assert isinstance(prediction["predictions"][0]["Units_Sold"], float)


def test_forecast_input_rejects_missing_and_extra_fields():
    from app.services.ai.forecasting.service import ForecastInput
    with pytest.raises(Exception):
        ForecastInput.model_validate({"Outlet": 1})
    with pytest.raises(Exception):
        ForecastInput.model_validate({"Outlet": 1, "ProductId": 2, "Lag_1": 1, "Lag_7": 1, "Rolling_Mean_7": 1, "Rolling_Mean_14": 1, "DayOfWeek": 1, "Month": 1, "DayOfYear": 1, "unexpected": 1})


def test_forecast_input_rejects_invalid_calendar_values():
    from app.services.ai.forecasting.service import ForecastInput
    with pytest.raises(Exception):
        ForecastInput.model_validate({"Outlet": 1, "ProductId": 2, "Lag_1": 1, "Lag_7": 1, "Rolling_Mean_7": 1, "Rolling_Mean_14": 1, "DayOfWeek": 7, "Month": 13, "DayOfYear": 367})


def test_model_2_contract_and_model_3_capacity_units():
    from app.services.ai.pooling.service import PoolingInput, pool_orders
    from app.services.ai.routing.service import order_delivery_amount
    with pytest.raises(Exception):
        PoolingInput.model_validate({"requirements": []})
    pooled = pool_orders(PoolingInput.model_validate({"requirements": [
        {"requirement_id": 1, "restaurant_id": 1, "ingredient": "Milk", "quantity": 1.5,
         "unit": "L", "delivery_date": "2030-01-01", "latitude": 19.076, "longitude": 72.8777},
        {"requirement_id": 2, "restaurant_id": 2, "ingredient": "Milk", "quantity": 2.5,
         "unit": "L", "delivery_date": "2030-01-01", "latitude": 19.0798, "longitude": 72.9011},
    ]}))
    assert len(pooled.groups) == 1
    assert pooled.groups[0]["total_pooled_quantity"] == pytest.approx(4.0)
    assert order_delivery_amount(1.25, "kg") == [1_250_000, 0]
    assert order_delivery_amount(250, "ml") == [0, 250_000]
    assert order_delivery_amount(3, "box") is None
