from datetime import date, timedelta

from app.database import SessionLocal
from app.models import User
from app.security import hash_password
from fastapi.testclient import TestClient
import pytest
from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client


def account(client, email, role, name, lat=None, lon=None):
    response = client.post("/api/auth/register", json={
        "email": email, "password": "secure-password-10", "role": role,
        "business_name": name, "latitude": lat, "longitude": lon,
    })
    assert response.status_code == 201, response.text
    login = client.post("/api/auth/login", json={"email": email, "password": "secure-password-10"})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}, login.json()["user"]


def test_contracted_dispatch_partner_portal_and_restaurant_tracking(client, monkeypatch):
    with SessionLocal() as db:
        admin = User(email="dispatch-admin@example.org", password_hash=hash_password("secure-password-10"),
                     role="admin", business_name="CPSID Admin")
        db.add(admin); db.commit()
    admin_login = client.post("/api/auth/login", json={"email": "dispatch-admin@example.org", "password": "secure-password-10"})
    admin_headers = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}
    supplier_headers, _ = account(client, "dispatch-supplier@example.org", "supplier", "Dispatch Supplier", 19.076, 72.8777)
    restaurant_headers, _ = account(client, "dispatch-restaurant@example.org", "restaurant", "Dispatch Kitchen", 19.079, 72.881)
    other_restaurant_headers, _ = account(client, "dispatch-other@example.org", "restaurant", "Other Kitchen", 19.08, 72.88)

    partner_response = client.post("/api/admin/delivery-partners", headers=admin_headers, json={
        "email": "contracted-logistics@example.org", "password": "secure-password-10",
        "business_name": "Contracted Logistics", "phone": "1234567890", "contract_reference": "CPSID-LOG-2026-01",
    })
    assert partner_response.status_code == 201, partner_response.text
    partner_login = client.post("/api/auth/login", json={"email": "contracted-logistics@example.org", "password": "secure-password-10"})
    assert partner_login.status_code == 200
    partner_headers = {"Authorization": f"Bearer {partner_login.json()['access_token']}"}

    listing = client.post("/api/listings", headers=supplier_headers, json={
        "ingredient": "Dispatch Tomatoes", "stock": 20, "price": 30, "unit": "kg", "moq": 1,
    })
    assert listing.status_code == 201, listing.text
    requirement = client.post("/api/requirements", headers=restaurant_headers, json={
        "ingredient": "Dispatch Tomatoes", "quantity": 4, "unit": "kg",
        "delivery_date": (date.today() + timedelta(days=2)).isoformat(),
    })
    order = client.post(f"/api/requirements/{requirement.json()['id']}/orders", headers=restaurant_headers,
                        json={"listing_id": listing.json()["id"], "quantity": 4})
    assert order.status_code == 201, order.text
    accepted = client.patch(f"/api/orders/{order.json()['id']}/status", headers=supplier_headers, json={"status": "accepted"})
    assert accepted.status_code == 200

    denied = client.post("/api/admin/deliveries/dispatch", headers=supplier_headers, json={
        "partner_id": partner_response.json()["id"], "order_ids": [order.json()["id"]],
    })
    assert denied.status_code == 403
    dispatched = client.post("/api/admin/deliveries/dispatch", headers=admin_headers, json={
        "partner_id": partner_response.json()["id"], "order_ids": [order.json()["id"]],
    })
    assert dispatched.status_code == 200, dispatched.text
    from app.services.ai.model_registry import registry
    order_id = order.json()["id"]
    initial_assignments = client.get("/api/deliveries/assigned", headers=partner_headers)
    assert initial_assignments.status_code == 200
    shipment_id = initial_assignments.json()[0]["shipment_id"]
    def fake_route(model, request):
        assert model == "route_optimization"
        assert "capacity" not in request["vehicles"][0]
        assert all("delivery" not in job for job in request["jobs"])
        return {"routes": [{"vehicle": partner_response.json()["id"], "geometry": "encoded-real-route",
            "distance": 7000, "duration": 1200,
            "steps": [{"type": "start"}, {"type": "job", "id": shipment_id}, {"type": "end"}]}], "unassigned": []}
    monkeypatch.setattr(registry, "predict", fake_route)
    planned = client.post("/api/deliveries/optimize", headers=partner_headers, json={})
    assert planned.status_code == 200, planned.text
    assert planned.json()["assigned_count"] == 1
    assert planned.json()["routes"][0]["geometry"] == "encoded-real-route"
    assignments = client.get("/api/deliveries/assigned", headers=partner_headers)
    assert assignments.status_code == 200
    assert [item["order_id"] for item in assignments.json()] == [order.json()["id"]]
    assert client.get("/api/deliveries/assigned", headers=restaurant_headers).status_code == 403

    tracking = client.get(f"/api/orders/{order.json()['id']}/delivery", headers=restaurant_headers)
    assert tracking.status_code == 200
    assert tracking.json()["partner"] == "Contracted Logistics"
    assert tracking.json()["route"]["stops"][0]["order_id"] == order_id
    assert client.get(f"/api/orders/{order.json()['id']}/delivery", headers=other_restaurant_headers).status_code == 404

    changed = client.patch(f"/api/deliveries/{assignments.json()[0]['shipment_id']}/status", headers=partner_headers,
                           json={"status": "picked_up"})
    assert changed.status_code == 200
    assert client.get(f"/api/orders/{order.json()['id']}/delivery", headers=restaurant_headers).json()["delivery_status"] == "picked_up"
