import time

import pytest
from fastapi.testclient import TestClient

from app import checks, config
from app.main import app


@pytest.fixture
def client(store, monkeypatch):
    monkeypatch.setattr(config, "DAILY_CHECK", False)
    checks.check()
    with TestClient(app) as client:
        yield client


def wait(client):
    for _ in range(100):
        if not client.get("/api/progress").json()["running"]:
            return
        time.sleep(0.05)
    raise AssertionError("the check never finished")


def test_the_dashboard_lists_what_is_waiting(client):
    data = client.get("/api/dashboard").json()
    assert data["numbers"]["products"] == 100
    order = data["orders"][0]
    assert order["total_cents"] == order["quantity"] * order["unit_cost_cents"]
    assert [o["worth_cents"] for o in data["orders"]] == sorted(
        (o["worth_cents"] for o in data["orders"]), reverse=True
    )


def test_every_product_page_loads(client):
    products = client.get("/api/products").json()
    assert len(products) == 100
    for p in products:
        detail = client.get(f"/api/products/{p['id']}").json()
        assert len(detail["history"]["units"]) == 56
        assert all(len(prices) == 57 for prices in detail["history"]["competitors"].values())
    assert client.get("/api/products/101").status_code == 404


def test_approving_moves_an_order_to_the_history(client):
    order = client.get("/api/dashboard").json()["orders"][0]
    assert client.post(f"/api/orders/{order['id']}/approve").status_code == 204
    assert order["id"] not in [o["id"] for o in client.get("/api/dashboard").json()["orders"]]
    assert client.get("/api/history").json()["orders"][0]["number"] == order["number"]

    again = client.post(f"/api/orders/{order['id']}/reject")
    assert (again.status_code, again.json()["detail"]) == (409, "This was already approved.")


def test_odd_requests_get_clear_answers(client):
    assert client.post("/api/orders/99999/approve").status_code == 404
    assert client.post("/api/orders/1/destroy").status_code == 404
    assert client.get("/api/orders/1/approve").status_code == 405  # a link or a prefetch cannot approve anything


def test_the_agent_page_and_its_conversation(client, model):
    assert client.get("/api/agent").json() == {"steps": [], "notes": []}
    refused = client.post("/api/agent/messages", json={"text": "Hello"})
    assert refused.status_code == 409 and "did not do this check" in refused.json()["detail"]
    assert client.post("/api/agent/messages", json={"text": ""}).status_code == 422
    assert client.post("/api/agent/messages", json={"text": "x" * 501}).status_code == 422


def test_rejecting_with_a_reason_leaves_a_note_that_can_be_forgotten(client):
    order = client.get("/api/dashboard").json()["orders"][0]
    assert client.post(f"/api/orders/{order['id']}/reject", json={"reason": "too much"}).status_code == 204
    note = client.get("/api/agent").json()["notes"][0]
    assert note["source"] == "owner" and "too much" in note["text"]
    assert client.delete(f"/api/notes/{note['id']}").status_code == 204
    assert client.get("/api/agent").json()["notes"] == []


def test_the_key_and_the_whole_conversation_stay_on_the_server(client, monkeypatch):
    monkeypatch.setattr(config, "AGENT_API_KEY", "very-secret")
    for path in ("dashboard", "agent", "progress", "products/39", "history"):
        text = client.get(f"/api/{path}").text
        assert "very-secret" not in text and "conversation" not in text


def test_the_buttons_that_run_things(client):
    today = client.get("/api/dashboard").json()["today"]
    assert client.post("/api/next-day").status_code == 202
    wait(client)
    assert client.get("/api/dashboard").json()["today"] > today
    assert client.post("/api/check").status_code == 202
    wait(client)


def test_the_first_visit_while_the_store_is_being_set_up(client, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "not-there-yet.db")
    assert client.get("/api/dashboard").json()["check"] is None
    assert not config.DB_PATH.exists()  # looking must not create an empty store


def test_pages_only_load_their_own_scripts(client):
    page = client.get("/")
    assert page.status_code == 200 and "Inventory Planner" in page.text
    assert "default-src 'self'" in page.headers["content-security-policy"]
