import pytest
from fastapi.testclient import TestClient

from app.main import app

@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client
    from app.database import engine
    engine.dispose()


def signup(client, email, role, business):
    response = client.post("/api/auth/register", json={"email":email,"password":"secure-password-10","role":role,"business_name":business})
    assert response.status_code == 201, response.text
    return response.json()


def auth(client, email):
    response=client.post("/api/auth/login",json={"email":email,"password":"secure-password-10"})
    assert response.status_code == 200, response.text
    result=response.json()
    return {"Authorization":f"Bearer {result['access_token']}"}


def test_register_login_and_role_protection(client):
    signup(client,"restaurant@example.com","restaurant","North Kitchen")
    headers=auth(client,"restaurant@example.com")
    current = client.get("/api/me",headers=headers)
    assert current.status_code == 200
    assert current.json()["role"] == "restaurant"
    assert client.post("/api/listings",headers=headers,json={"ingredient":"Tomato","stock":10,"price":2,"unit":"kg"}).status_code == 403


def test_privileged_signup_waits_for_admin_approval(client):
    from sqlalchemy import select
    from app.database import SessionLocal
    from app.models import User, DeliveryPartnerContract
    from app.security import hash_password

    assert client.post("/api/auth/register", json={"email":"unapproved@example.org", "password":"secure-password-10",
        "role":"admin", "business_name":"Unapproved Admin"}).status_code == 422
    req = client.post("/api/auth/access-requests", json={
        "email": "new-admin@example.org", "password": "secure-password-10",
        "role_requested": "admin", "business_name": "Second CPSID Admin",
    })
    assert req.status_code == 202, req.text
    request_id = req.json()["id"]
    assert req.json()["status"] == "pending"
    assert client.post("/api/auth/login", json={"email":"new-admin@example.org", "password":"secure-password-10"}).status_code == 401
    assert client.post("/api/auth/access-requests", json={
        "email": "new-admin@example.org", "password": "secure-password-10",
        "role_requested": "admin", "business_name": "Duplicate request",
    }).status_code == 409

    with SessionLocal() as db:
        bootstrap = User(email="bootstrap-admin@example.org", password_hash=hash_password("secure-password-10"),
                         role="admin", business_name="Bootstrap Admin")
        db.add(bootstrap); db.commit()
    admin_headers = auth(client, "bootstrap-admin@example.org")
    restaurant_headers = auth(client, "restaurant@example.com")
    assert client.get("/api/admin/access-requests", headers=restaurant_headers).status_code == 403
    queue = client.get("/api/admin/access-requests", headers=admin_headers)
    assert queue.status_code == 200
    listed = next(item for item in queue.json() if item["id"] == request_id)
    assert listed["status"] == "pending" and "password_hash" not in listed
    assert client.post(f"/api/admin/access-requests/{request_id}/approve", headers=admin_headers, json={}).status_code == 200
    logged_in = client.post("/api/auth/login", json={"email":"new-admin@example.org", "password":"secure-password-10"})
    assert logged_in.status_code == 200 and logged_in.json()["user"]["role"] == "admin"
    with SessionLocal() as db:
        account = db.scalar(select(User).where(User.email == "new-admin@example.org"))
        assert account and account.role == "admin"

    delivery_request = client.post("/api/auth/access-requests", json={
        "email": "delivery-company@example.org", "password": "secure-password-10",
        "role_requested": "delivery_partner", "business_name": "City Delivery Co", "phone": "555-0100",
    })
    assert delivery_request.status_code == 202
    delivery_id = delivery_request.json()["id"]
    assert client.post("/api/admin/access-requests/{}/approve".format(delivery_id), headers=admin_headers, json={}).status_code == 422
    assert client.post("/api/auth/login", json={"email":"delivery-company@example.org", "password":"secure-password-10"}).status_code == 401
    approved = client.post(f"/api/admin/access-requests/{delivery_id}/approve", headers=admin_headers,
                           json={"contract_reference":"CPSID-CONTRACT-01"})
    assert approved.status_code == 200, approved.text
    assert approved.json()["role"] == "delivery_partner"
    with SessionLocal() as db:
        partner = db.scalar(select(User).where(User.email == "delivery-company@example.org"))
        contract = db.scalar(select(DeliveryPartnerContract).where(DeliveryPartnerContract.partner_id == partner.id))
        assert contract and contract.contract_reference == "CPSID-CONTRACT-01"
    partner_login = client.post("/api/auth/login", json={"email":"delivery-company@example.org", "password":"secure-password-10"})
    assert partner_login.status_code == 200 and partner_login.json()["user"]["role"] == "delivery_partner"


def test_procurement_matching_and_acceptance(client):
    signup(client,"supplier@example.com","supplier","Fresh Farms")
    signup(client,"buyer@example.com","restaurant","Good Plate")
    supplier=auth(client,"supplier@example.com"); buyer=auth(client,"buyer@example.com")
    assert client.get("/api/me",headers=supplier).json()["role"] == "supplier"
    listing=client.post("/api/listings",headers=supplier,json={"ingredient":"Tomato","stock":40,"price":50.125,"unit":"kg","moq":5,"lead_time_days":1}).json()
    assert listing["price"] == 50.125
    from datetime import date, timedelta
    requirement=client.post("/api/requirements",headers=buyer,json={"ingredient":"Tomato","quantity":10.5,"unit":"kg","budget":600,"delivery_date":(date.today()+timedelta(days=4)).isoformat()}).json()
    offers=client.get(f"/api/requirements/{requirement['id']}/offers",headers=buyer).json()
    assert offers[0]["listing_id"] == listing["id"]
    assert offers[0]["quantity"] == 10.5
    order=client.post(f"/api/requirements/{requirement['id']}/orders",headers=buyer,json={"listing_id":listing["id"],"quantity":10.5})
    assert order.status_code == 201
    assert order.json()["status"] == "pending_supplier"
    assert order.json()["quantity"] == 10.5
    assert order.json()["unit_price"] == 50.125
    accepted=client.patch(f"/api/orders/{order.json()['id']}/status",headers=supplier,json={"status":"accepted"})
    assert accepted.json()["status"] == "accepted"
    assert client.patch(f"/api/orders/{order.json()['id']}/status",headers=buyer,json={"status":"delivered"}).status_code == 422


def test_accepted_order_cancellation_restores_stock_and_delivery_fulfills_requirement(client):
    from datetime import date, timedelta
    signup(client, "lifecycle-supplier@example.org", "supplier", "Lifecycle Supply")
    signup(client, "lifecycle-buyer@example.org", "restaurant", "Lifecycle Kitchen")
    supplier = auth(client, "lifecycle-supplier@example.org")
    buyer = auth(client, "lifecycle-buyer@example.org")
    listing = client.post("/api/listings", headers=supplier, json={
        "ingredient": "Brown Rice", "stock": 20, "price": 30, "unit": "kg", "moq": 1,
    }).json()
    due = (date.today() + timedelta(days=3)).isoformat()
    req = client.post("/api/requirements", headers=buyer, json={
        "ingredient": "Brown Rice", "quantity": 5, "unit": "kg", "delivery_date": due,
    }).json()
    order = client.post(f"/api/requirements/{req['id']}/orders", headers=buyer, json={
        "listing_id": listing["id"], "quantity": 5,
    }).json()
    accepted = client.patch(f"/api/orders/{order['id']}/status", headers=supplier, json={"status": "accepted"})
    assert accepted.status_code == 200, accepted.text
    assert client.get("/api/listings", headers=supplier).json()[0]["stock"] == 15
    cancelled = client.patch(f"/api/orders/{order['id']}/status", headers=buyer, json={"status": "cancelled"})
    assert cancelled.status_code == 200, cancelled.text
    assert client.get("/api/listings", headers=supplier).json()[0]["stock"] == 20
    assert client.get("/api/requirements", headers=buyer).json()[0]["status"] == "open"

    req2 = client.post("/api/requirements", headers=buyer, json={
        "ingredient": "Brown Rice", "quantity": 4, "unit": "kg", "delivery_date": due,
    }).json()
    order2 = client.post(f"/api/requirements/{req2['id']}/orders", headers=buyer, json={
        "listing_id": listing["id"], "quantity": 4,
    }).json()
    assert client.patch(f"/api/orders/{order2['id']}/status", headers=supplier, json={"status": "accepted"}).status_code == 200
    for status in ("preparing", "dispatched", "delivered"):
        response = client.patch(f"/api/orders/{order2['id']}/status", headers=supplier, json={"status": status})
        assert response.status_code == 200, response.text
    assert any(item["id"] == req2["id"] and item["status"] == "fulfilled" for item in client.get("/api/requirements", headers=buyer).json())


def test_bulk_orders_submit_atomically_and_enforce_restaurant_role_and_ownership(client):
    from datetime import date, timedelta
    signup(client, "bulk-order-supplier@example.org", "supplier", "Bulk Order Supply")
    signup(client, "bulk-order-owner@example.org", "restaurant", "Bulk Order Kitchen")
    signup(client, "bulk-order-other@example.org", "restaurant", "Other Kitchen")
    supplier = auth(client, "bulk-order-supplier@example.org")
    owner = auth(client, "bulk-order-owner@example.org")
    other = auth(client, "bulk-order-other@example.org")
    due = (date.today() + timedelta(days=4)).isoformat()
    created = []
    for name in ("Bulk Cumin", "Bulk Fennel"):
        listing = client.post("/api/listings", headers=supplier, json={
            "ingredient": name, "stock": 50, "price": 40, "unit": "kg", "moq": 1,
        }).json()
        req = client.post("/api/requirements", headers=owner, json={
            "ingredient": name, "quantity": 3.5, "unit": "kg", "delivery_date": due,
        }).json()
        created.append((listing, req))
    invalid = client.post("/api/orders/bulk", headers=owner, json={"rows": [
        {"requirement_id": created[0][1]["id"], "listing_id": created[0][0]["id"]},
        {"requirement_id": created[1][1]["id"], "listing_id": 999999},
    ]})
    assert invalid.status_code == 200 and invalid.json()["submitted"] is False
    assert client.get("/api/orders", headers=owner).json() == []
    successful = client.post("/api/orders/bulk", headers=owner, json={"rows": [
        {"requirement_id": req["id"], "listing_id": listing["id"]} for listing, req in created
    ]})
    assert successful.status_code == 200, successful.text
    assert successful.json()["submitted"] is True and successful.json()["created"] == 2
    assert [order["quantity"] for order in successful.json()["orders"]] == [3.5, 3.5]
    assert client.post("/api/orders/bulk", headers=other, json={"rows": [
        {"requirement_id": created[0][1]["id"], "listing_id": created[0][0]["id"]}
    ]}).json()["submitted"] is False
    assert client.post("/api/orders/bulk", headers=supplier, json={"rows": [
        {"requirement_id": created[0][1]["id"], "listing_id": created[0][0]["id"]}
    ]}).status_code == 403


def test_supplier_acceptance_cannot_oversell_listing_stock(client):
    from datetime import date, timedelta
    signup(client, "stock-guard-supplier@example.org", "supplier", "Stock Guard Supply")
    signup(client, "stock-guard-buyer@example.org", "restaurant", "Stock Guard Kitchen")
    supplier = auth(client, "stock-guard-supplier@example.org")
    buyer = auth(client, "stock-guard-buyer@example.org")
    listing = client.post("/api/listings", headers=supplier, json={
        "ingredient": "Stock Guard Oil", "stock": 5, "price": 80, "unit": "litre", "moq": 1,
    }).json()
    due = (date.today() + timedelta(days=3)).isoformat()
    orders = []
    for _ in range(2):
        req = client.post("/api/requirements", headers=buyer, json={
            "ingredient": "Stock Guard Oil", "quantity": 4, "unit": "litre", "delivery_date": due,
        }).json()
        orders.append(client.post(f"/api/requirements/{req['id']}/orders", headers=buyer, json={
            "listing_id": listing["id"], "quantity": 4,
        }).json())
    first = client.patch(f"/api/orders/{orders[0]['id']}/status", headers=supplier, json={"status": "accepted"})
    assert first.status_code == 200, first.text
    second = client.patch(f"/api/orders/{orders[1]['id']}/status", headers=supplier, json={"status": "accepted"})
    assert second.status_code == 409
    assert client.get("/api/listings", headers=supplier).json()[0]["stock"] == 1


def test_bulk_order_endpoint_accepts_configured_100_row_limit(client):
    from datetime import date, timedelta
    signup(client, "hundred-order-supplier@example.org", "supplier", "Hundred Order Supply")
    signup(client, "hundred-order-buyer@example.org", "restaurant", "Hundred Order Kitchen")
    supplier = auth(client, "hundred-order-supplier@example.org")
    buyer = auth(client, "hundred-order-buyer@example.org")
    listing = client.post("/api/listings", headers=supplier, json={
        "ingredient": "Bulk Wheat", "stock": 1000, "price": 15, "unit": "kg", "moq": 1,
    }).json()
    due = (date.today() + timedelta(days=4)).isoformat()
    requirement_ids = []
    for index in range(100):
        req = client.post("/api/requirements", headers=buyer, json={
            "ingredient": "Bulk Wheat", "quantity": 1, "unit": "kg", "delivery_date": due,
        })
        assert req.status_code == 201, req.text
        requirement_ids.append(req.json()["id"])
    submitted = client.post("/api/orders/bulk", headers=buyer, json={
        "rows": [{"requirement_id": requirement_id, "listing_id": listing["id"]}
                 for requirement_id in requirement_ids],
    })
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["submitted"] is True
    assert submitted.json()["created"] == 100


def test_ai_pool_recommends_discount_supplier_and_waits_for_all_restaurants_to_confirm(client):
    from datetime import date, timedelta
    signup(client, "pooldeal-kitchen-a@example.org", "restaurant", "Pool Deal Kitchen A")
    signup(client, "pooldeal-kitchen-b@example.org", "restaurant", "Pool Deal Kitchen B")
    signup(client, "pooldeal-supplier-a@example.org", "supplier", "Target Discount Supplier")
    signup(client, "pooldeal-supplier-b@example.org", "supplier", "Nearby Standard Supplier")
    kitchen_a = auth(client, "pooldeal-kitchen-a@example.org")
    kitchen_b = auth(client, "pooldeal-kitchen-b@example.org")
    supplier_a = auth(client, "pooldeal-supplier-a@example.org")
    supplier_b = auth(client, "pooldeal-supplier-b@example.org")
    assert client.patch("/api/me", headers=kitchen_a, json={"latitude": 19.0, "longitude": 72.0}).status_code == 200
    assert client.patch("/api/me", headers=kitchen_b, json={"latitude": 19.005, "longitude": 72.0}).status_code == 200
    assert client.patch("/api/me", headers=supplier_a, json={"latitude": 19.003, "longitude": 72.002}).status_code == 200
    assert client.patch("/api/me", headers=supplier_b, json={"latitude": 19.002, "longitude": 72.001}).status_code == 200
    discounted = client.post("/api/listings", headers=supplier_a, json={
        "ingredient": "Pool Deal Rice", "stock": 100, "price": 100, "unit": "kg", "moq": 1,
        "lead_time_days": 1, "pool_discount_min_quantity": 25, "pool_discount_percent": 10,
    })
    assert discounted.status_code == 201, discounted.text
    assert discounted.json()["pool_discount_min_quantity"] == 25
    standard = client.post("/api/listings", headers=supplier_b, json={
        "ingredient": "Pool Deal Rice", "stock": 100, "price": 95, "unit": "kg", "moq": 1,
        "lead_time_days": 1,
    })
    assert standard.status_code == 201, standard.text
    due = (date.today() + timedelta(days=7)).isoformat()
    req_a = client.post("/api/requirements", headers=kitchen_a, json={
        "ingredient": "Pool Deal Rice", "quantity": 10, "unit": "kg", "budget": 1000, "delivery_date": due,
    }).json()
    req_b = client.post("/api/requirements", headers=kitchen_b, json={
        "ingredient": "Pool Deal Rice", "quantity": 20, "unit": "kg", "budget": 2000, "delivery_date": due,
    }).json()
    pooled = client.post("/api/ai/order-pooling?radius_km=5&min_restaurants=2", headers=kitchen_a)
    assert pooled.status_code == 200, pooled.text
    group = next(row for row in pooled.json()["groups"] if row["ingredient"] == "Pool Deal Rice")
    assert group["total_pooled_quantity"] == 30
    assert [row["requirement_id"] for row in pooled.json()["allocations"]] == [req_a["id"]]
    recommendation = next(row for row in pooled.json()["supplier_recommendations"] if row["group_id"] == group["group_id"])
    best = recommendation["candidates"][0]
    assert best["supplier"] == "Target Discount Supplier"
    assert best["discount_target_hit"] is True
    assert best["discount_percent"] == 10
    assert best["supplier_distance_km"] > 0

    join_a = client.post("/api/ai/order-pooling/confirm?radius_km=5&min_restaurants=2", headers=kitchen_a,
                        json={"group_id": group["group_id"], "listing_id": best["listing_id"]})
    assert join_a.status_code == 200, join_a.text
    assert join_a.json()["status"] == "awaiting_restaurants"
    assert join_a.json()["orders_created"] == 0
    assert client.get("/api/orders", headers=kitchen_a).json() == []
    different_supplier = next(row for row in recommendation["candidates"] if row["listing_id"] != best["listing_id"])
    conflict = client.post("/api/ai/order-pooling/confirm?radius_km=5&min_restaurants=2", headers=kitchen_a,
                           json={"group_id": group["group_id"], "listing_id": different_supplier["listing_id"]})
    assert conflict.status_code == 409
    withdrawn = client.delete(f"/api/ai/order-pooling/deals/{join_a.json()['deal_id']}/participation", headers=kitchen_a)
    assert withdrawn.status_code == 204
    assert client.get("/api/ai/order-pooling/deals", headers=kitchen_b).json() == []
    join_a = client.post("/api/ai/order-pooling/confirm?radius_km=5&min_restaurants=2", headers=kitchen_a,
                         json={"group_id": group["group_id"], "listing_id": best["listing_id"]})
    assert join_a.status_code == 200
    pending_for_b = client.get("/api/ai/order-pooling/deals", headers=kitchen_b)
    assert pending_for_b.status_code == 200
    assert pending_for_b.json()[0]["you_confirmed"] is False
    join_b = client.post("/api/ai/order-pooling/confirm?radius_km=5&min_restaurants=2", headers=kitchen_b,
                         json={"group_id": group["group_id"], "listing_id": best["listing_id"]})
    assert join_b.status_code == 200, join_b.text
    assert join_b.json()["status"] == "sent_to_supplier"
    assert join_b.json()["orders_created"] == 2
    assert len(client.get("/api/orders", headers=kitchen_a).json()) == 1
    assert client.get("/api/orders", headers=supplier_a).json()[0]["unit_price"] == 90
    assert client.get("/api/orders", headers=supplier_b).json() == []
    supplier_deals = client.get("/api/ai/order-pooling/supplier-deals", headers=supplier_a)
    assert supplier_deals.status_code == 200 and len(supplier_deals.json()) == 1
    supplier_deal = supplier_deals.json()[0]
    assert len(supplier_deal["orders"]) == 2
    partial_accept = client.patch(f"/api/orders/{supplier_deal['orders'][0]['id']}/status", headers=supplier_a,
                                  json={"status": "accepted"})
    assert partial_accept.status_code == 409
    accepted_pool = client.post(f"/api/ai/order-pooling/supplier-deals/{supplier_deal['deal_id']}/accept",
                                headers=supplier_a)
    assert accepted_pool.status_code == 200, accepted_pool.text
    assert accepted_pool.json()["accepted_orders"] == 2
    assert client.get("/api/listings", headers=supplier_a).json()[0]["stock"] == 70
    first_order_id = client.get("/api/orders", headers=kitchen_a).json()[0]["id"]
    partial_cancel = client.patch(f"/api/orders/{first_order_id}/status", headers=kitchen_a,
                                  json={"status": "cancelled"})
    assert partial_cancel.status_code == 409
    participant_deal = client.get("/api/ai/order-pooling/deals", headers=kitchen_a).json()[0]
    cancelled_pool = client.post(f"/api/ai/order-pooling/deals/{participant_deal['deal_id']}/cancel",
                                 headers=kitchen_a)
    assert cancelled_pool.status_code == 200, cancelled_pool.text
    assert cancelled_pool.json()["cancelled_orders"] == 2
    assert client.get("/api/listings", headers=supplier_a).json()[0]["stock"] == 100
    assert client.get("/api/requirements", headers=kitchen_a).json()[0]["status"] == "open"


def test_model_reload_endpoint_and_product_forecast(client):
    signup(client,"forecast@example.org","restaurant","Forecast Cafe")
    headers=auth(client,"forecast@example.org")
    from app.services.ai.model_registry import registry
    result=client.post("/api/ai/models/reload",headers=headers)
    assert result.status_code == 200, result.text
    states={m["name"]:m["status"] for m in result.json()}
    assert states["demand_forecasting"] == "Available"
    assert states["order_pooling"] == "Available"
    from app.config import settings
    assert states["route_optimization"] == ("Available" if settings.ors_api_key else "Error")
    if states["route_optimization"] == "Available":
        route_detail = next(model["detail"] for model in result.json() if model["name"] == "route_optimization")
        assert "connectivity is checked" in route_detail
    assert client.get("/api/ai/models",headers=headers).json()[0]["status"] == "Available"
    loaded=registry._loaded["demand_forecasting"]
    outlet=loaded.named_steps["preprocess"].named_transformers_["outlet"].categories_[0][0]
    if hasattr(outlet,"item"):
        outlet=outlet.item()
    response=client.post("/api/ai/forecast",headers=headers,json={"Outlet":outlet,"ProductId":2,"Lag_1":1,"Lag_7":1,"Rolling_Mean_7":1,"Rolling_Mean_14":1,"DayOfWeek":1,"Month":1,"DayOfYear":1})
    assert response.status_code == 200, response.text
    assert isinstance(response.json()["predictions"][0]["Units_Sold"], float)


def test_ingredient_source_records_are_restaurant_scoped(client):
    signup(client,"forecast-owner@example.org","restaurant","Forecast Owner")
    signup(client,"forecast-other@example.org","restaurant","Other Restaurant")
    signup(client,"forecast-supplier@example.org","supplier","Forecast Supplier")
    owner=auth(client,"forecast-owner@example.org")
    other=auth(client,"forecast-other@example.org")
    supplier=auth(client,"forecast-supplier@example.org")
    payload={"outlet_code":"O1","product_id":42,"sales_date":"2025-01-01","units_sold":0.5}
    saved=client.post("/api/ai/sales",headers=owner,json=payload)
    assert saved.status_code == 201, saved.text
    assert client.post("/api/ai/sales",headers=owner,json=payload).status_code == 409
    assert client.get("/api/ai/sales",headers=other).json() == []
    assert client.post("/api/ai/sales",headers=supplier,json=payload).status_code == 403
    assert client.post("/api/ai/ingredient-forecast",headers=supplier).status_code == 403
    assert client.put("/api/ai/inventory",headers=owner,json={"ingredient":"Rice","unit":"kg","current_stock":2,"reserved_stock":3}).status_code == 422


def test_smart_bulk_add_roles_validation_and_alias_duplicates(client):
    from datetime import date, timedelta
    signup(client,"smart-bulk-restaurant@example.com","restaurant","Bulk Kitchen")
    signup(client,"smart-bulk-supplier@example.com","supplier","Bulk Supply")
    restaurant=auth(client,"smart-bulk-restaurant@example.com")
    supplier=auth(client,"smart-bulk-supplier@example.com")
    due=(date.today()+timedelta(days=4)).isoformat()
    requirements=client.post("/api/ingredients/bulk",headers=restaurant,json={"rows":[
        {"ingredient":"Tomatoes","quantity":4.5,"unit":"kg","delivery_date":due,"budget":120},
        {"ingredient":"Tomato","quantity":2,"unit":"kg","delivery_date":due,"budget":100},
        {"ingredient":"Milk","quantity":2,"unit":"kg","delivery_date":due,"budget":None},
        {"ingredient":"Rice","quantity":1,"unit":"kg","delivery_date":due,"budget":12.5},
    ]})
    assert requirements.status_code == 200, requirements.text
    assert requirements.json()["created"] == 1
    assert requirements.json()["duplicates"] == 1
    assert requirements.json()["invalid"] == 2
    assert client.get("/api/requirements",headers=restaurant).json() == []
    assert client.get("/api/ingredients/records",headers=restaurant).json()["total"] == 1
    listings=client.post("/api/ingredients/bulk",headers=supplier,json={"rows":[
        {"ingredient":"Onions","stock":80,"unit":"kg","price":22.5,"moq":2,"lead_time_days":2,"delivery_capacity":50},
        {"ingredient":"Onion","stock":45,"unit":"kg","price":21,"moq":1,"lead_time_days":1},
        {"ingredient":"Rice","stock":0,"unit":"kg","price":40,"moq":1,"lead_time_days":1},
    ]})
    assert listings.status_code == 200, listings.text
    assert listings.json()["created"] == 1
    assert listings.json()["duplicates"] == 1
    assert listings.json()["invalid"] == 1
    wrong_role=client.post("/api/ingredients/bulk",headers=restaurant,json={"rows":[{"ingredient":"Rice","stock":1,"price":1,"unit":"kg"}]})
    assert wrong_role.status_code == 200 and wrong_role.json()["invalid"] == 1


def test_search_add_filters_paginates_and_bulk_adds_selected_ingredients(client):
    from datetime import date, timedelta
    signup(client,"search-add@example.com","restaurant","Search Kitchen")
    headers=auth(client,"search-add@example.com")
    base=client.get("/api/ingredients/existing",headers=headers)
    assert base.status_code == 200, base.text
    assert base.json()["total"] >= 10
    assert "Vegetables" in base.json()["categories"]
    assert "kg" in base.json()["units"]

    alias=client.get("/api/ingredients/existing",headers=headers,params={"q":"tAmAt","category":"veg","unit_filter":"kg"})
    assert alias.status_code == 200
    assert any(row["ingredient"] == "Tomato" and row["unit"] == "kg" for row in alias.json()["items"])
    assert all(row["category"].casefold().find("veg") >= 0 for row in alias.json()["items"])
    assert all(row["unit"] == "kg" for row in alias.json()["items"])

    first=client.get("/api/ingredients/existing",headers=headers,params={"category":"Grains","limit":1,"offset":0}).json()
    second=client.get("/api/ingredients/existing",headers=headers,params={"category":"Grains","limit":1,"offset":1}).json()
    assert first["total"] >= 2 and len(first["items"]) == len(second["items"]) == 1
    assert (first["items"][0]["ingredient"],first["items"][0]["unit"]) != (second["items"][0]["ingredient"],second["items"][0]["unit"])

    due=(date.today()+timedelta(days=2)).isoformat()
    selected=[alias.json()["items"][0], first["items"][0]]
    rows=[{"ingredient":item["ingredient"],"quantity":2,"unit":item["unit"],"delivery_date":due,"budget":100} for item in selected]
    created=client.post("/api/ingredients/bulk",headers=headers,json={"rows":rows})
    assert created.status_code == 200 and created.json()["created"] == 2


def test_csv_and_excel_preview_confirm_history_and_errors(client):
    import csv
    import io
    from datetime import date, timedelta
    from openpyxl import Workbook
    from fastapi.responses import Response
    signup(client,"smart-import-rest@example.com","restaurant","Import Kitchen")
    signup(client,"smart-import-supp@example.com","supplier","Import Supply")
    restaurant=auth(client,"smart-import-rest@example.com")
    supplier=auth(client,"smart-import-supp@example.com")
    due=(date.today()+timedelta(days=3)).isoformat()
    csv_data=f"ingredient,quantity,unit,delivery_date,budget\nTomato,5,kg,{due},100\nTomatoes,2,kg,{due},100\n,2,kg,{due},\n=CMD,0,kg,{due},10\n"
    preview=client.post("/api/ingredients/import/preview",headers=restaurant,files={"file":("kitchen.csv",csv_data.encode(),"text/csv")})
    assert preview.status_code == 201, preview.text
    assert preview.json()["summary"]["total"] == 4
    assert preview.json()["summary"]["duplicates"] == 1
    assert preview.json()["summary"]["invalid"] == 2
    assert client.get("/api/requirements",headers=restaurant).json() == []
    error_report=client.get(f"/api/ingredients/import/{preview.json()['batch_id']}/errors.csv",headers=restaurant)
    assert error_report.status_code == 200
    assert "'=CMD" in error_report.content.decode("utf-8-sig")
    confirmed=client.post(f"/api/ingredients/import/{preview.json()['batch_id']}/confirm",headers=restaurant)
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["created"] == 1
    assert confirmed.json()["skipped"] == 1
    assert confirmed.json()["failed"] == 2
    assert client.get("/api/ingredients/import/history",headers=restaurant).json()[0]["status"] == "completed"

    workbook=Workbook(); sheet=workbook.active
    sheet.append(["ingredient","stock","unit","price","moq","lead_time_days","delivery_capacity"])
    sheet.append(["Cumin",20,"kg",240,2,2,10])
    buffer=io.BytesIO(); workbook.save(buffer)
    excel=client.post("/api/ingredients/import/preview",headers=supplier,files={"file":("stock.xlsx",buffer.getvalue(),"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert excel.status_code == 201, excel.text
    assert excel.json()["summary"]["valid"] == 1
    assert client.get("/api/listings",headers=supplier).json() == []
    committed=client.post(f"/api/ingredients/import/{excel.json()['batch_id']}/confirm",headers=supplier)
    assert committed.status_code == 200, committed.text
    assert committed.json()["created"] == 1
    assert client.get("/api/ingredients/template?format=xlsx",headers=supplier).status_code == 200
    assert client.get("/api/ingredients/template?format=csv",headers=restaurant).status_code == 200
    assert client.post("/api/ingredients/import/preview",headers=restaurant,files={"file":("bad.txt",b"bad","text/plain")}).status_code == 415
    assert client.post("/api/ingredients/import/preview",headers=restaurant,files={"file":("missing.csv",b"ingredient,quantity\nRice,3","text/csv")}).status_code == 422


def test_smart_manager_catalogue_previous_drafts_and_account_isolation(client):
    from datetime import date, timedelta
    signup(client,"smart-save-owner@example.com","restaurant","Saved Kitchen")
    signup(client,"smart-save-other@example.com","restaurant","Other Kitchen")
    owner=auth(client,"smart-save-owner@example.com"); other=auth(client,"smart-save-other@example.com")
    found=client.get("/api/ingredients/catalogue?q=Tamatar",headers=owner)
    assert found.status_code == 200
    assert found.json()["items"][0]["standard_name"] == "Tomato"
    existing=client.get("/api/ingredients/existing?q=Tamatar",headers=owner)
    assert any(row["ingredient"] == "Tomato" for row in existing.json()["items"])
    suggestion=client.post("/api/ingredients/catalogue/suggestions",headers=owner,json={"standard_name":"Purple Yam","category":"Vegetables","compatible_units":["kg","g"],"aliases":["Ratalu"]})
    assert suggestion.status_code == 201, suggestion.text
    assert suggestion.json()["verified"] is False
    assert client.get("/api/ingredients/catalogue?q=Purple%20Yam",headers=owner).json()["items"] == []
    draft=client.post("/api/ingredients/drafts",headers=owner,json={"title":"Weekly draft","rows":[{"ingredient":"Rice","quantity":3,"unit":"kg"}]})
    assert draft.status_code == 201
    draft_id=draft.json()["id"]
    assert client.get(f"/api/ingredients/drafts/{draft_id}",headers=other).status_code == 404
    assert client.get("/api/requirements",headers=owner).json() == []
    updated=client.put(f"/api/ingredients/drafts/{draft_id}",headers=owner,json={"title":"Updated","rows":[{"ingredient":"Rice","quantity":4,"unit":"kg"}]})
    assert updated.status_code == 200
    assert client.get("/api/ingredients/drafts",headers=owner).json()[0]["rows"][0]["quantity"] == 4
    due=(date.today()+timedelta(days=2)).isoformat()
    req=client.post("/api/ingredients/bulk",headers=owner,json={"rows":[{"ingredient":"Salt","quantity":2,"unit":"kg","delivery_date":due}]})
    assert req.status_code == 200 and req.json()["created"] == 1
    previous=client.get("/api/ingredients/previous",headers=owner)
    assert previous.status_code == 200
    assert any(row["ingredient"] == "Salt" for group in previous.json() for row in group["rows"])
    assert client.get("/api/ingredients/records",headers=other).json()["items"] == []
    assert client.delete(f"/api/ingredients/drafts/{draft_id}",headers=owner).status_code == 204


def test_bulk_edit_archive_restore_delete_and_order_retention(client):
    from datetime import date, timedelta
    signup(client,"smart-edit-owner@example.com","restaurant","Edit Kitchen")
    signup(client,"smart-edit-other@example.com","restaurant","Other Edit Kitchen")
    signup(client,"smart-edit-supplier@example.com","supplier","Edit Supplier")
    owner=auth(client,"smart-edit-owner@example.com"); other=auth(client,"smart-edit-other@example.com"); supplier=auth(client,"smart-edit-supplier@example.com")
    due=(date.today()+timedelta(days=5)).isoformat()
    created=client.post("/api/ingredients/bulk",headers=owner,json={"rows":[{"ingredient":"Lentils","quantity":3,"unit":"kg","delivery_date":due,"budget":200},{"ingredient":"Garlic","quantity":2,"unit":"kg","delivery_date":due}]})
    ids=[r["id"] for r in client.get("/api/ingredients/records",headers=owner).json()["items"]]
    edited=client.post("/api/ingredients/bulk-update",headers=owner,json={"ids":ids,"changes":{"quantity":4}})
    assert edited.json()["updated"] == 2
    invalid_edit=client.post("/api/ingredients/bulk-update",headers=owner,json={"ids":[ids[0]],"changes":{"budget":12.5}})
    assert invalid_edit.json()["failed"] == 1
    assert client.post("/api/ingredients/bulk-update",headers=other,json={"ids":ids,"changes":{"quantity":99}}).json()["failed"] == 2
    archive=client.post("/api/ingredients/archive",headers=owner,json={"ids":ids,"action":"archive"})
    assert archive.json()["succeeded"] == 2
    assert len(client.get("/api/requirements",headers=owner).json()) == 0
    restored=client.post("/api/ingredients/archive",headers=owner,json={"ids":ids,"action":"restore"})
    assert restored.json()["succeeded"] == 2
    deleted=client.post("/api/ingredients/archive",headers=owner,json={"ids":ids,"action":"delete"})
    assert deleted.json()["succeeded"] == 2

    # Published requirements are separate from manager records and retain order history.
    listing=client.post("/api/listings",headers=supplier,json={"ingredient":"Chickpeas","stock":60,"price":25,"unit":"kg","moq":1})
    req=client.post("/api/requirements",headers=owner,json={"ingredient":"Chickpeas","quantity":5,"unit":"kg","delivery_date":due})
    order=client.post(f"/api/requirements/{req.json()['id']}/orders",headers=owner,json={"listing_id":listing.json()["id"],"quantity":5})
    assert order.status_code == 201
    assert client.get("/api/requirements",headers=owner).json()[0]["id"] == req.json()["id"]
    listing_result=client.post("/api/ingredients/archive",headers=supplier,json={"ids":[listing.json()["id"]],"action":"delete"})
    assert listing_result.json()["results"][0]["status"] == "archived"
    assert client.get("/api/orders",headers=owner).json()[0]["id"] == order.json()["id"]


def test_saved_ingredients_create_separate_reviewed_bulk_requirements(client):
    from datetime import date, timedelta
    signup(client,"bridge-restaurant@example.com","restaurant","Bridge Kitchen")
    signup(client,"bridge-supplier@example.com","supplier","Bridge Supply")
    restaurant=auth(client,"bridge-restaurant@example.com"); supplier=auth(client,"bridge-supplier@example.com")
    due=(date.today()+timedelta(days=4)).isoformat()
    saved=client.post("/api/ingredients/bulk",headers=restaurant,json={"rows":[
        {"ingredient":"Tomato","quantity":5,"unit":"kg","delivery_date":due,"budget":400},
        {"ingredient":"Onion","quantity":3,"unit":"kg","delivery_date":due,"budget":200}]})
    assert saved.status_code == 200 and saved.json()["created"] == 2
    assert client.get("/api/requirements",headers=restaurant).json() == []
    selected=client.get("/api/ingredients/records",headers=restaurant).json()["items"]
    published=client.post("/api/requirements/bulk",headers=restaurant,json={"rows":[
        {"ingredient":item["ingredient"],"quantity":item["quantity"],"unit":item["unit"],
         "budget":item["budget"],"delivery_date":item["delivery_date"]} for item in selected]})
    assert published.status_code == 200 and published.json()["created"] == 2
    requirements=client.get("/api/requirements",headers=restaurant).json()
    assert len(requirements) == 2
    assert client.post("/api/requirements/bulk",headers=supplier,json={"rows":[]}).status_code == 403
    assert client.get("/api/ingredients/records",headers=supplier).json()["items"] == []
    duplicate=client.post("/api/requirements/bulk",headers=restaurant,json={"rows":[
        {"ingredient":requirements[0]["ingredient"],"quantity":requirements[0]["quantity"],
         "unit":requirements[0]["unit"],"budget":requirements[0]["budget"],
         "delivery_date":requirements[0]["delivery_date"]}]})
    assert duplicate.status_code == 200 and duplicate.json()["duplicates"] == 1


def test_requirements_bulk_accepts_one_ten_and_one_hundred_rows_and_preserves_matching(client):
    from datetime import date, timedelta
    signup(client,"bulk-counts-restaurant@example.com","restaurant","Bulk Counts Kitchen")
    signup(client,"bulk-counts-supplier@example.com","supplier","Bulk Counts Supplier")
    signup(client,"bulk-counts-other@example.com","restaurant","Other Kitchen")
    restaurant=auth(client,"bulk-counts-restaurant@example.com"); supplier=auth(client,"bulk-counts-supplier@example.com"); other=auth(client,"bulk-counts-other@example.com")
    due=(date.today()+timedelta(days=5)).isoformat()
    listing=client.post("/api/listings",headers=supplier,json={"ingredient":"Tomato","stock":1000,"price":12.5,"unit":"kg","moq":1})
    assert listing.status_code == 201
    single=client.post("/api/requirements/bulk",headers=restaurant,json={"rows":[{"ingredient":"Tomato","quantity":0.5,"unit":"kg","delivery_date":due,"budget":100}]})
    assert single.status_code == 200 and single.json()["created"] == 1
    ten_rows=[{"ingredient":f"Ten ingredient {i}","quantity":i+0.25,"unit":"kg","delivery_date":due} for i in range(10)]
    ten=client.post("/api/requirements/bulk",headers=restaurant,json={"rows":ten_rows})
    assert ten.status_code == 200 and ten.json()["created"] == 10
    hundred_rows=[{"ingredient":f"Hundred ingredient {i}","quantity":i+0.5,"unit":"kg","delivery_date":due} for i in range(100)]
    hundred=client.post("/api/requirements/bulk",headers=restaurant,json={"rows":hundred_rows})
    assert hundred.status_code == 200 and hundred.json()["created"] == 100
    assert len(client.get("/api/requirements",headers=restaurant).json()) == 111
    assert client.get("/api/requirements",headers=other).json() == []
    visible=client.get("/api/requirements",headers=supplier).json()
    assert len(visible) == 1 and visible[0]["ingredient"] == "Tomato"
    bad_budget=client.post("/api/requirements/bulk",headers=restaurant,json={"rows":[
        {"ingredient":"Tomato","quantity":1.5,"unit":"kg","delivery_date":due,"budget":10.25}]})
    assert bad_budget.json()["invalid"] == 1 and bad_budget.json()["created"] == 0
    alias_due=(date.today()+timedelta(days=6)).isoformat()
    alias_duplicates=client.post("/api/requirements/bulk",headers=restaurant,json={"rows":[
        {"ingredient":"Tomatoes","quantity":1,"unit":"kg","delivery_date":alias_due},
        {"ingredient":"Tomato","quantity":2,"unit":"kg","delivery_date":alias_due}]})
    assert alias_duplicates.json()["created"] == 1 and alias_duplicates.json()["duplicates"] == 1


def test_requirements_bulk_rolls_back_on_database_failure(client):
    from app.database import SessionLocal, get_db
    from app.main import app
    signup(client,"requirements-rollback@example.com","restaurant","Rollback Kitchen")
    headers=auth(client,"requirements-rollback@example.com")
    def broken_session():
        db=SessionLocal(); db.commit=lambda: (_ for _ in ()).throw(RuntimeError("test transaction failure"))
        try: yield db
        finally: db.rollback(); db.close()
    app.dependency_overrides[get_db]=broken_session
    try:
        response=client.post("/api/requirements/bulk",headers=headers,json={"rows":[
            {"ingredient":"Bulk rollback one","quantity":1,"unit":"kg","delivery_date":"2030-01-01"},
            {"ingredient":"Bulk rollback two","quantity":2,"unit":"kg","delivery_date":"2030-01-01"}]})
        assert response.status_code == 500
    finally:
        app.dependency_overrides.pop(get_db,None)
    assert client.get("/api/requirements",headers=headers).json() == []


def test_bulk_database_failure_rolls_back_every_row(client):
    from app.database import SessionLocal, get_db
    from app.main import app
    signup(client,"smart-rollback@example.com","restaurant","Rollback Kitchen")
    headers=auth(client,"smart-rollback@example.com")
    def broken_session():
        db=SessionLocal()
        db.commit=lambda: (_ for _ in ()).throw(RuntimeError("test transaction failure"))
        try: yield db
        finally: db.rollback(); db.close()
    app.dependency_overrides[get_db]=broken_session
    try:
        response=client.post("/api/ingredients/bulk",headers=headers,json={"rows":[
            {"ingredient":"Peas","quantity":2,"unit":"kg","delivery_date":"2030-01-01"},
            {"ingredient":"Beans","quantity":3,"unit":"kg","delivery_date":"2030-01-01"}]})
        assert response.status_code == 500
    finally:
        app.dependency_overrides.pop(get_db,None)
    assert client.get("/api/requirements",headers=headers).json() == []


def test_catalogue_admin_verifies_suggestions_and_aliases(client):
    from app.database import SessionLocal
    from app.models import User, IngredientCatalog, IngredientAlias
    from app.security import hash_password
    signup(client,"suggestor@example.com","restaurant","Suggestion Kitchen")
    suggestor=auth(client,"suggestor@example.com")
    proposal=client.post("/api/ingredients/catalogue/suggestions",headers=suggestor,json={"standard_name":"Bottle Gourd","category":"Vegetables","compatible_units":["kg","g"],"aliases":["Lauki"]})
    assert proposal.status_code == 201
    db=SessionLocal()
    admin=User(email="catalogue-admin@example.com",password_hash=hash_password("catalogue-admin-password"),role="admin",business_name="Catalogue Admin")
    db.add(admin); db.commit(); db.close()
    admin_login=client.post("/api/auth/login",json={"email":"catalogue-admin@example.com","password":"catalogue-admin-password"})
    assert admin_login.status_code == 200
    admin_headers={"Authorization":f"Bearer {admin_login.json()['access_token']}"}
    assert client.get("/api/ingredients/catalogue?include_pending=true",headers=suggestor).status_code == 403
    assert client.get("/api/ingredients/catalogue?include_pending=true",headers=admin_headers).status_code == 200
    verified=client.patch(f"/api/ingredients/catalogue/{proposal.json()['id']}/verify",headers=admin_headers)
    assert verified.status_code == 200 and verified.json()["verified"] is True
    db=SessionLocal()
    alias=db.query(IngredientAlias).filter(IngredientAlias.ingredient_id==proposal.json()["id"]).one()
    alias_id=alias.id
    db.close()
    assert client.patch(f"/api/ingredients/catalogue/aliases/{alias_id}/verify",headers=admin_headers).json()["verified"] is True
    assert client.get("/api/ingredients/catalogue?q=Lauki",headers=suggestor).json()["items"][0]["standard_name"] == "Bottle Gourd"


def test_import_row_limit_and_template_headers(client):
    from datetime import date, timedelta
    signup(client,"large-import@example.com","restaurant","Large Import Kitchen")
    headers=auth(client,"large-import@example.com")
    due=(date.today()+timedelta(days=4)).isoformat()
    content="ingredient,quantity,unit,delivery_date,budget\n"+"".join(f"Item {i},1,kg,{due},\n" for i in range(501))
    response=client.post("/api/ingredients/import/preview",headers=headers,files={"file":("large.csv",content.encode(),"text/csv")})
    assert response.status_code == 413
    template=client.get("/api/ingredients/template?format=csv",headers=headers)
    assert template.status_code == 200
    assert template.text.splitlines()[0] == "ingredient,quantity,unit,delivery_date,budget"
