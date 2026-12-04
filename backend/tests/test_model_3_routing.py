from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client
    from app.database import engine
    engine.dispose()


def signup(client, email, role, name, latitude, longitude):
    response = client.post("/api/auth/register", json={
        "email": email, "password": "secure-password-10", "role": role,
        "business_name": name, "latitude": latitude, "longitude": longitude,
    })
    assert response.status_code == 201, response.text
    login = client.post("/api/auth/login", json={"email": email, "password": "secure-password-10"})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}, login.json()["user"]


def test_vroom_adapter_sends_server_side_credentials_and_sanitizes_errors(tmp_path, monkeypatch):
    from app.config import settings
    from app.services.ai.routing.service import RoutingAdapter, RouteOptimizationError

    monkeypatch.setattr(settings, "ors_api_key", "private-test-credential")
    monkeypatch.setattr(settings, "ors_vroom_url", "https://routing.example/vroom/v0")
    adapter = RoutingAdapter()
    adapter.load(str(tmp_path))
    assert adapter.health_check(adapter)

    class OkResponse:
        is_error = False
        def json(self):
            return {"routes": [{"vehicle": 7, "steps": []}], "unassigned": []}

    calls = {}
    def fake_post(url, **kwargs):
        calls.update(url=url, **kwargs)
        return OkResponse()

    monkeypatch.setattr("app.services.ai.routing.service.httpx.post", fake_post)
    result = adapter.predict(adapter, {"vehicles": [{"id": 7}], "jobs": [{"id": 4}]})
    assert calls["url"] == "https://routing.example/vroom/v0"
    assert calls["headers"]["Authorization"] == "private-test-credential"
    assert result["routes"][0]["vehicle"] == 7

    class ErrorResponse:
        is_error = True
        status_code = 503
        text = "private-test-credential provider details"

    monkeypatch.setattr("app.services.ai.routing.service.httpx.post", lambda *args, **kwargs: ErrorResponse())
    with pytest.raises(RouteOptimizationError) as caught:
        adapter.predict(adapter, {"vehicles": [{"id": 7}], "jobs": [{"id": 4}]})
    assert "HTTP 503" in str(caught.value)
    assert "private-test-credential" not in str(caught.value)


def test_vehicle_access_capacity_validation_and_supplier_route_assignment(client, monkeypatch):
    from app.services.ai.model_registry import registry
    from app.models import DeliveryRouteAssignment
    from app.database import SessionLocal

    supplier_headers, supplier = signup(client, "model3-route-supplier@example.org", "supplier", "Route Supply", 19.0760, 72.8777)
    other_headers, _ = signup(client, "model3-route-other@example.org", "supplier", "Other Supply", 19.08, 72.88)
    buyer_headers, buyer = signup(client, "model3-route-buyer@example.org", "restaurant", "Route Kitchen", 19.0790, 72.8810)

    assert client.get("/api/delivery/vehicles", headers=buyer_headers).status_code == 403
    invalid = client.post("/api/delivery/vehicles", headers=supplier_headers, json={"name": "Empty Van"})
    assert invalid.status_code == 422
    vehicle_response = client.post("/api/delivery/vehicles", headers=supplier_headers, json={
        "name": "Van 1", "capacity_weight_kg": 120, "capacity_volume_liters": 2,
    })
    assert vehicle_response.status_code == 201, vehicle_response.text
    vehicle = vehicle_response.json()
    assert client.put(f"/api/delivery/vehicles/{vehicle['id']}", headers=other_headers, json={
        "name": "Attempted takeover", "capacity_weight_kg": 10, "capacity_volume_liters": 0,
    }).status_code == 404

    listing = client.post("/api/listings", headers=supplier_headers, json={
        "ingredient": "Route Tomato", "stock": 50, "price": 20, "unit": "kg", "moq": 1,
    })
    assert listing.status_code == 201, listing.text
    requirement = client.post("/api/requirements", headers=buyer_headers, json={
        "ingredient": "Route Tomato", "quantity": 5.25, "unit": "kg", "delivery_date": (date.today() + timedelta(days=2)).isoformat(),
    })
    assert requirement.status_code == 201, requirement.text
    order = client.post(f"/api/requirements/{requirement.json()['id']}/orders", headers=buyer_headers,
                        json={"listing_id": listing.json()["id"], "quantity": 5.25})
    assert order.status_code == 201, order.text
    accepted = client.patch(f"/api/orders/{order.json()['id']}/status", headers=supplier_headers, json={"status": "accepted"})
    assert accepted.status_code == 200

    def fake_predict(name, payload):
        assert name == "route_optimization"
        assert payload["vehicles"][0]["id"] == vehicle["id"]
        assert payload["vehicles"][0]["capacity"] == [120_000_000, 2_000_000]
        assert payload["jobs"][0]["delivery"] == [5_250_000, 0]
        assert payload["jobs"][0]["location"] == [buyer["longitude"], buyer["latitude"]]
        return {"routes": [{"vehicle": vehicle["id"], "distance": 12340, "duration": 1850,
            "delivery": [5_250_000, 0], "steps": [
                {"type": "start"}, {"type": "job", "id": order.json()["id"], "arrival": 900, "load": [0, 0]}, {"type": "end"}]}], "unassigned": []}

    monkeypatch.setattr(registry, "predict", fake_predict)
    planned = client.post("/api/ai/route-optimization", headers=supplier_headers, json={})
    assert planned.status_code == 200, planned.text
    result = planned.json()
    assert result["assigned_count"] == 1
    assert result["routes"][0]["stops"][0]["order_id"] == order.json()["id"]
    assert result["routes"][0]["distance_km"] == 12.34
    assert client.post("/api/ai/route-optimization", headers=buyer_headers, json={}).status_code == 403
    assert client.get("/api/ai/route-optimization/history", headers=other_headers).json() == []
    assert client.get("/api/ai/route-optimization/history", headers=supplier_headers).json()[0]["plan_id"] == result["plans"][0]["plan_id"]
    with SessionLocal() as db:
        assignment = db.query(DeliveryRouteAssignment).filter_by(order_id=order.json()["id"]).one()
        assert assignment.vehicle_id == vehicle["id"]


def test_route_adapter_registry_uses_existing_model_3_folder(monkeypatch):
    from app.config import settings
    from app.services.ai.model_registry import BACKEND_ROOT, ModelRegistry

    monkeypatch.setattr(settings, "ors_api_key", "test-key")
    registry = ModelRegistry(BACKEND_ROOT / "model_configs" / "model_registry.yaml")
    route_path = registry.resolve_artifact_path(registry.entries["route_optimization"]["model_dir"])
    assert route_path == BACKEND_ROOT / "models" / "model_3_route_optimization"
    outcome = registry.reload("route_optimization")
    assert outcome[0]["status"] == "Available", outcome[0]
