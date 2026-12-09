"""Route, auth and database tests. A temporary SQLite file; no network."""

import pytest
from fastapi.testclient import TestClient

from backend import db
from backend.services import ai_weights, algorith, providers


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    for name in ("TRAVEL_PROVIDER", "DUFFEL_API_KEY", "ANTHROPIC_API_KEY", "CLAUDE_MODEL"):
        monkeypatch.delenv(name, raising=False)
    db.init_db()
    from backend.main import app
    return TestClient(app)


def login(client, email="a@example.com"):
    r = client.post("/signup", json={"email": email, "password": "longenough1"})
    assert r.status_code == 200
    return {"Authorization": "Bearer " + r.json()["token"]}


# --- providers through the routes -------------------------------------------

def test_flights_and_stays_use_sample_without_keys(client):
    r = client.get("/flights", params={"origin": "YOW", "destination": "LHR", "date": "2026-04-11"})
    assert r.status_code == 200 and r.json() == [] and r.headers["X-Data-Source"] == "sample"
    r = client.get("/stays", params={"destination": "London", "check_in": "2026-04-11", "check_out": "2026-04-14"})
    assert r.status_code == 200 and r.json() == [] and r.headers["X-Data-Source"] == "sample"
    assert client.get("/data-source").json() == {"travel": "sample", "weights": "preset"}


def test_bad_dates_are_rejected(client):
    r = client.get("/flights", params={"origin": "YOW", "destination": "LHR", "date": "tomorrow"})
    assert r.status_code == 422


def test_provider_failure_becomes_502(client, monkeypatch):
    class Broken:
        name = "duffel"

        def search_flights(self, **kw):
            raise providers.ProviderError("Duffel answered with HTTP 500.")

    monkeypatch.setattr("backend.search_routes.get_provider", lambda: Broken())
    r = client.get("/flights", params={"origin": "YOW", "destination": "LHR", "date": "2026-04-11"})
    assert r.status_code == 502 and "HTTP 500" in r.json()["detail"]
    assert r.headers["X-Data-Source"] == "duffel"


# --- rank routes -------------------------------------------------------------

STAYS = [{"name": "Hotel Sol", "pricePerNight": 120, "rating": 4.5},
         {"name": "Cozy Loft", "pricePerNight": 80, "rating": 4.1}]


def test_stays_rank_keeps_its_old_shape_and_adds_weights_source(client):
    r = client.post("/stays/rank", json={"stays": STAYS, "budget": 600, "nights": 4, "mode": "cheapest"})
    body = r.json()
    assert r.status_code == 200
    assert [x["name"] for x in body["results"]] == ["Cozy Loft", "Hotel Sol"]
    assert {"results", "warning", "weights"} <= set(body) and body["weights_source"] == "preset"


def test_custom_weights_report_custom(client):
    r = client.post("/stays/rank", json={"stays": STAYS, "budget": 600, "nights": 4,
                                         "weights": {"price": 0, "rating": 1}})
    assert r.json()["weights_source"] == "custom" and r.json()["results"][0]["name"] == "Hotel Sol"


def test_new_rank_routes(client):
    flights = [{"name": "A", "price": 400, "stops": 0, "durationMin": 300},
               {"name": "B", "price": 200, "stops": 1, "durationMin": 500}]
    r = client.post("/flights/rank", json={"flights": flights, "budget": 600})
    assert r.status_code == 200 and len(r.json()["results"]) == 2
    r = client.post("/activities/rank", json={"activities": [{"name": "Hike", "price": 0}],
                                              "budget": 100, "interests": ["hike"]})
    assert r.json()["results"][0]["name"] == "Hike"
    r = client.post("/restaurants/rank", json={"restaurants": [{"name": "Ramen", "priceLevel": 1}],
                                               "budget": 50})
    assert r.json()["results"][0]["name"] == "Ramen"


def test_rank_request_limits(client):
    base = {"budget": 100, "nights": 2}
    assert client.post("/stays/rank", json={**base, "stays": [{}] * 501}).status_code == 422
    assert client.post("/stays/rank", json={**base, "stays": [], "top_n": 0}).status_code == 422
    assert client.post("/stays/rank", json={**base, "stays": [], "nights": 9999}).status_code == 422
    assert client.post("/stays/rank", json={**base, "stays": [], "request_text": "x" * 2000}).status_code == 422
    assert client.post("/activities/rank", json={"budget": 1, "activities": [], "interests": ["a"] * 21}).status_code == 422


def test_empty_list_and_zero_budget_are_fine(client):
    r = client.post("/stays/rank", json={"stays": [], "budget": 0, "nights": 2})
    assert r.status_code == 200 and r.json()["results"] == []


def test_ai_weights_used_when_request_text_given(client, monkeypatch):
    full = {c: dict(w) for c, w in algorith.PRESETS["nicest"].items()}
    monkeypatch.setattr(ai_weights, "weights_for_request", lambda text, trip, mode: (full, "ai"))
    r = client.post("/stays/rank", json={"stays": STAYS, "budget": 600, "nights": 4,
                                         "request_text": "luxury honeymoon",
                                         "trip": {"destination": "Paris", "days": 4}})
    assert r.json()["weights_source"] == "ai" and r.json()["results"][0]["name"] == "Hotel Sol"


def test_request_text_without_key_falls_back_to_preset(client):
    r = client.post("/stays/rank", json={"stays": STAYS, "budget": 600, "nights": 4,
                                         "request_text": "luxury honeymoon"})
    assert r.json()["weights_source"] == "preset"


# --- auth and trips ----------------------------------------------------------

def test_passwords_are_stored_hashed(client):
    login(client)
    with db.get_connection() as conn:
        stored = conn.execute("SELECT password_hash FROM users").fetchone()[0]
    assert "longenough1" not in stored and ":" in stored


def test_login_wrong_password_and_unknown_user(client):
    login(client)
    assert client.post("/login", json={"email": "a@example.com", "password": "wrongpassword"}).status_code == 401
    assert client.post("/login", json={"email": "nobody@example.com", "password": "longenough1"}).status_code == 401
    assert client.post("/login", json={"email": "a@example.com", "password": "longenough1"}).status_code == 200


def test_huge_password_is_rejected_before_hashing(client):
    r = client.post("/signup", json={"email": "a@example.com", "password": "x" * 100_000})
    assert r.status_code == 422


def test_expired_session_is_refused(client):
    headers = login(client)
    assert client.get("/me", headers=headers).status_code == 200
    with db.get_connection() as conn:
        conn.execute("UPDATE sessions SET created_at = datetime('now', '-31 days')")
    assert client.get("/me", headers=headers).status_code == 401


def test_trips_are_private_and_need_login(client):
    assert client.get("/trips").status_code == 401
    mine, theirs = login(client), login(client, "b@example.com")
    assert client.put("/trips/t1", json={"title": "Paris"}, headers=mine).status_code == 200
    assert client.put("/trips/t1", json={"title": "hijack"}, headers=theirs).status_code == 409
    assert client.get("/trips", headers=theirs).json() == []
    assert client.get("/trips", headers=mine).json() == [{"title": "Paris"}]
    assert client.put("/trips/" + "x" * 101, json={}, headers=mine).status_code == 422


def test_sql_injection_in_trip_id_is_just_a_string(client):
    headers = login(client)
    evil = "x'; DROP TABLE trips;--"
    assert client.put("/trips/" + evil, json={"a": 1}, headers=headers).status_code == 200
    assert client.get("/trips", headers=headers).json() == [{"a": 1}]
