from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.models import Requirement, User
from app.services.ai.model_registry import BACKEND_ROOT, ModelRegistry, registry
from app.services.ai.pooling.location_based import PoolingInput, pool_orders


def requirement(requirement_id, restaurant_id, ingredient="Milk", quantity=1.0, unit="L",
                day="2030-01-01", latitude=19.076, longitude=72.8777):
    return {
        "requirement_id": requirement_id,
        "restaurant_id": restaurant_id,
        "ingredient": ingredient,
        "quantity": quantity,
        "unit": unit,
        "delivery_date": day,
        "latitude": latitude,
        "longitude": longitude,
    }


def test_dbscan_pools_nearby_matching_demand_and_preserves_allocations():
    payload = PoolingInput.model_validate({
        "radius_km": 5,
        "min_restaurants": 2,
        "requirements": [
            requirement(11, 1, quantity=2.5),
            requirement(12, 2, quantity=3.0, latitude=19.0798, longitude=72.9011),
            requirement(13, 2, quantity=1.5, latitude=19.0798, longitude=72.9011),
        ],
    })

    result = pool_orders(payload)

    assert len(result.groups) == 1
    group = result.groups[0]
    assert group["total_pooled_quantity"] == pytest.approx(7.0)
    assert group["restaurant_count"] == 2
    assert len(result.allocations) == 3
    assert sum(row["quantity"] for row in result.allocations) == pytest.approx(group["total_pooled_quantity"])
    assert {row["requirement_id"] for row in result.allocations} == {11, 12, 13}
    assert result.unpooled == []


def test_pooling_does_not_merge_different_ingredients_units_or_dates():
    rows = [
        requirement(1, 1, ingredient="Tomato", unit="kg"),
        requirement(2, 2, ingredient="Onion", unit="kg", latitude=19.0798, longitude=72.9011),
        requirement(3, 3, ingredient="Milk", unit="ml", latitude=19.0798, longitude=72.9011),
        requirement(4, 4, ingredient="Milk", unit="L", day="2030-01-02", latitude=19.0798, longitude=72.9011),
    ]
    result = pool_orders(PoolingInput.model_validate({"requirements": rows, "radius_km": 5}))

    assert result.groups == []
    assert {item["requirement_id"] for item in result.unpooled} == {1, 2, 3, 4}


def test_missing_coordinates_and_distant_restaurants_are_reported_unpooled():
    rows = [
        requirement(1, 1, latitude=None, longitude=None),
        requirement(2, 2, latitude=19.076, longitude=72.8777),
        requirement(3, 3, latitude=28.6139, longitude=77.2090),
    ]
    result = pool_orders(PoolingInput.model_validate({"requirements": rows, "radius_km": 5}))

    assert result.groups == []
    reasons = {item["requirement_id"]: item["reason"] for item in result.unpooled}
    assert "location is missing" in reasons[1].lower()
    assert "location cluster" in reasons[2].lower()
    assert "location cluster" in reasons[3].lower()


def test_pooling_input_rejects_invalid_coordinates_and_limits():
    with pytest.raises(Exception):
        PoolingInput.model_validate({"requirements": [requirement(1, 1, latitude=91)]})
    with pytest.raises(Exception):
        PoolingInput.model_validate({"requirements": [requirement(1, 1, latitude=None)]})
    with pytest.raises(Exception):
        PoolingInput.model_validate({"requirements": [requirement(1, 1)], "min_restaurants": 1})


def test_model_registry_loads_model_2_without_a_serialized_pooling_artifact():
    model_registry = ModelRegistry(BACKEND_ROOT / "model_configs" / "model_registry.yaml")

    outcome = model_registry.reload("order_pooling")

    assert outcome[0]["status"] == "Available", outcome[0]
    states = {entry["name"]: entry["status"] for entry in model_registry.status()}
    assert states["order_pooling"] == "Available"
    assert states["route_optimization"] == "Not Installed"
    assert model_registry.predict("order_pooling", {
        "requirements": [
            requirement(1, 1),
            requirement(2, 2, quantity=2, latitude=19.0798, longitude=72.9011),
        ],
        "radius_km": 5,
        "min_restaurants": 2,
    })["groups"][0]["total_pooled_quantity"] == pytest.approx(3)


def test_pooling_api_is_restaurant_only_and_reads_open_database_requirements(monkeypatch):
    from app.main import app, current_user

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    TestSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    db = TestSession()
    one = User(email="pool-one@example.test", password_hash="x", role="restaurant", business_name="One",
               latitude=19.076, longitude=72.8777)
    two = User(email="pool-two@example.test", password_hash="x", role="restaurant", business_name="Two",
               latitude=19.0798, longitude=72.9011)
    supplier = User(email="pool-supplier@example.test", password_hash="x", role="supplier", business_name="Supply")
    db.add_all([one, two, supplier])
    db.flush()
    db.add_all([
        Requirement(restaurant_id=one.id, ingredient="Milk", quantity=2, unit="L", delivery_date=date.today() + timedelta(days=5), status="open"),
        Requirement(restaurant_id=two.id, ingredient="Milk", quantity=3, unit="L", delivery_date=date.today() + timedelta(days=5), status="open"),
        Requirement(restaurant_id=two.id, ingredient="Onion", quantity=4, unit="kg", delivery_date=date.today() + timedelta(days=5), status="cancelled"),
    ])
    db.commit()

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[current_user] = lambda: one
    try:
        client = TestClient(app)
        registry.reload("order_pooling")
        response = client.post("/api/ai/order-pooling")
        assert response.status_code == 200, response.text
        body = response.json()
        assert len(body["groups"]) == 1
        assert body["groups"][0]["total_pooled_quantity"] == pytest.approx(5)
        assert len(body["allocations"]) == 1
        assert body["allocations"][0]["restaurant_id"] == one.id

        app.dependency_overrides[current_user] = lambda: supplier
        denied = client.post("/api/ai/order-pooling")
        assert denied.status_code == 403
    finally:
        app.dependency_overrides.pop(current_user, None)
        app.dependency_overrides.pop(get_db, None)
        db.close()
        Base.metadata.drop_all(engine)
        engine.dispose()
        from app.database import engine as application_engine
        application_engine.dispose()
