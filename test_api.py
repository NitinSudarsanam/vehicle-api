import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

import auth
import database
import rate_limit
from main import app


def vin(prefix):
    """Pad prefix with zeros to a valid 17-character VIN."""
    return prefix.ljust(17, "0")


VIN = "1HGCM82633A004352"

VEHICLE = {
    "vin": VIN,
    "manufacturer_name": "Honda",
    "description": "Sedan",
    "horse_power": 158,
    "model_name": "Civic",
    "model_year": 2024,
    "purchase_price": "23950.10",
    "fuel_type": "gasoline",
}


def make_key(role):
    """Create an API key with the given role and return its Authorization header."""
    conn = sqlite3.connect(database.DB_PATH)
    try:
        key = auth.create_key(conn, name=f"test {role}", role=role)
    finally:
        conn.close()
    return {"Authorization": f"Bearer {key}"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Test client backed by a fresh database file, sending a writer key."""
    monkeypatch.setattr(database, "DB_PATH", str(tmp_path / "test.db"))
    rate_limit._requests.clear()
    with TestClient(app) as client:
        client.headers.update(make_key("writer"))
        yield client


def add(client, **fields):
    """Create a vehicle with VEHICLE defaults overridden by fields."""
    response = client.post("/vehicle", json={**VEHICLE, **fields})
    assert response.status_code == 201, response.text
    return response.json()


def vins(response):
    """Return the VINs from a vehicle list response."""
    assert response.status_code == 200, response.text
    return [v["vin"] for v in response.json()]


# --- CRUD -----------------------------------------------------------------------------


def test_create_and_get(client):
    response = client.post("/vehicle", json=VEHICLE)
    assert response.status_code == 201
    assert response.json() == VEHICLE
    assert client.get(f"/vehicle/{VIN}").json() == VEHICLE


def test_list_returns_all_vehicles(client):
    assert vins(client.get("/vehicle")) == []
    add(client, vin=vin("XYZ789"))
    add(client, vin=VIN)
    assert vins(client.get("/vehicle")) == [VIN, vin("XYZ789")]


def test_update_replaces_all_fields(client):
    add(client)
    updated = {**VEHICLE, "description": "Coupe", "horse_power": 200, "purchase_price": "21000.00"}
    response = client.put(f"/vehicle/{VIN}", json=updated)
    assert response.status_code == 200
    assert response.json() == updated
    assert client.get(f"/vehicle/{VIN}").json() == updated


# Same as vin("KBC123"), but the first letter is the Kelvin sign (U+212A), not K.
# Python lowercases it to "k"; SQLite does not, so it must not match.
KELVIN_VIN = "\u212aBC12300000000000"


@pytest.mark.parametrize("url_vin", [vin("XYZ789"), KELVIN_VIN])
def test_update_rejects_vin_mismatch(client, url_vin):
    add(client, vin=vin("KBC123"))
    response = client.put(f"/vehicle/{url_vin}", json={**VEHICLE, "vin": vin("KBC123"), "horse_power": 999})
    assert response.status_code == 422
    assert client.get(f"/vehicle/{vin('KBC123')}").json()["horse_power"] == 158


def test_delete(client):
    add(client)
    response = client.delete(f"/vehicle/{VIN}")
    assert response.status_code == 204
    assert response.content == b""
    assert client.delete(f"/vehicle/{VIN}").status_code == 404


def test_unknown_vin_returns_404(client):
    assert client.get(f"/vehicle/{VIN}").json() == {"errors": [f"Vehicle {VIN} not found"]}
    assert client.put(f"/vehicle/{VIN}", json=VEHICLE).status_code == 404


def test_vin_is_case_insensitive(client):
    add(client)
    assert client.post("/vehicle", json={**VEHICLE, "vin": VIN.lower()}).status_code == 422
    assert client.get(f"/vehicle/{VIN.lower()}").json()["vin"] == VIN

    response = client.put(f"/vehicle/{VIN.lower()}", json={**VEHICLE, "vin": "1HgCm82633a004352"})
    assert response.status_code == 200
    assert response.json()["vin"] == VIN  # stored casing is kept

    assert client.delete(f"/vehicle/{VIN.lower()}").status_code == 204


# --- Validation: 400 vs 422 -----------------------------------------------------------


@pytest.mark.parametrize("method, body, content_type", [
    ("post", "{bad", "application/json"),
    ("post", "", "application/json"),
    ("post", "[]", "application/json"),
    ("post", f'{{"vin": "{VIN}"}}', "text/plain"),
    ("put", "{bad", "application/json"),
])
def test_unparseable_body_returns_400(client, method, body, content_type):
    url = "/vehicle" if method == "post" else f"/vehicle/{VIN}"
    response = client.request(method, url, content=body, headers={"Content-Type": content_type})
    assert response.status_code == 400
    assert "errors" in response.json()


@pytest.mark.parametrize("field, value", [
    ("vin", "1HGCM82633A00435-"),
    ("vin", "A" * 16),
    ("vin", "A" * 18),
    ("description", "x" * 1001),
    ("horse_power", "158"),
    ("horse_power", 158.5),
    ("horse_power", 0),
    ("horse_power", 10_001),
    ("model_year", 1885),
    ("model_year", 2101),
    ("purchase_price", "-0.01"),
    ("purchase_price", "1.999"),
    ("purchase_price", "10000000000.00"),
])
def test_invalid_field_returns_422(client, field, value):
    response = client.post("/vehicle", json={**VEHICLE, field: value})
    assert response.status_code == 422
    assert response.json()["errors"][0].startswith(f"{field}:")


def test_all_missing_null_and_blank_fields_are_reported(client):
    response = client.post("/vehicle", json={})
    assert response.status_code == 422
    assert sorted(response.json()["errors"]) == sorted(f"{field}: Field required" for field in VEHICLE)

    body = {
        "manufacturer_name": " ",
        "description": " ",
        "horse_power": None,
        "model_name": " ",
        "model_year": 2024,
        "purchase_price": "1.00",
        "fuel_type": " ",
    }
    response = client.post("/vehicle", json=body)
    assert response.status_code == 422
    fields = sorted(error.split(":")[0] for error in response.json()["errors"])
    assert fields == ["description", "fuel_type", "horse_power", "manufacturer_name", "model_name", "vin"]


def test_unknown_field_returns_422(client):
    response = client.post("/vehicle", json={**VEHICLE, "horsepower": 158})
    assert response.status_code == 422
    assert response.json()["errors"][0].startswith("horsepower:")


def test_boundary_values_are_accepted(client):
    vehicle = {
        **VEHICLE,
        "description": "x" * 1000,
        "horse_power": 10_000,
        "model_year": 1886,
        "purchase_price": "9999999999.99",
    }
    assert add(client, **vehicle) == vehicle
    assert add(client, vin=vin("B"), horse_power=1, model_year=2100, purchase_price="0")["purchase_price"] == "0.00"


def test_text_fields_are_trimmed(client):
    vehicle = add(client, vin=f" {VIN} ", fuel_type=" diesel ")
    assert (vehicle["vin"], vehicle["fuel_type"]) == (VIN, "diesel")


@pytest.mark.parametrize("price, stored", [
    ("10.100", "10.10"),
    (23950.1, "23950.10"),
])
def test_price_is_returned_with_two_decimals(client, price, stored):
    assert add(client, purchase_price=price)["purchase_price"] == stored
    assert client.get(f"/vehicle/{VIN}").json()["purchase_price"] == stored


# --- Listing: filters, sorting, pagination --------------------------------------------

A1, B2, C3 = vin("A1"), vin("B2"), vin("C3")


@pytest.fixture
def fleet(client):
    """Three vehicles that differ in every filter and sort field."""
    add(client, vin=A1, manufacturer_name="Honda", model_name="Civic", fuel_type="gasoline", model_year=2020, purchase_price="900.00")
    add(client, vin=B2, manufacturer_name="Ford", model_name="F150", fuel_type="diesel", model_year=2024, purchase_price="10000.00")
    add(client, vin=C3, manufacturer_name="honda", model_name="Accord", fuel_type="gasoline", model_year=2022, purchase_price="5000.50")
    return client


@pytest.mark.parametrize("query, expected", [
    ("manufacturer_name=HONDA", [A1, C3]),
    ("manufacturer_name=%20honda%20", [A1, C3]),
    ("model_name=accord", [C3]),
    ("fuel_type=Diesel", [B2]),
    ("model_year=2020", [A1]),
    ("fuel_type=gasoline&model_year=2022", [C3]),
])
def test_filters(fleet, query, expected):
    assert vins(fleet.get(f"/vehicle?{query}")) == expected


def test_sort_by_price_is_numeric(fleet):
    assert vins(fleet.get("/vehicle?sort=purchase_price")) == [A1, C3, B2]
    assert vins(fleet.get("/vehicle?sort=purchase_price&order=desc")) == [B2, C3, A1]


def test_pagination(fleet):
    assert vins(fleet.get("/vehicle?limit=2")) == [A1, B2]
    assert vins(fleet.get("/vehicle?limit=2&offset=2")) == [C3]


@pytest.mark.parametrize("query", [
    "sort=color",
    "order=up",
    "limit=0",
    "limit=1001",
    "offset=-1",
    "offset=99999999999999999999",
    "model_year=99999999999999999999",
    "fuel_type=",
    "make=Honda",
])
def test_invalid_list_query_returns_422(client, query):
    response = client.get(f"/vehicle?{query}")
    assert response.status_code == 422
    assert "errors" in response.json()


# --- Batch ----------------------------------------------------------------------------


def statuses(response):
    """Return the per-item statuses from a batch response."""
    assert response.status_code == 207, response.text
    return [r["status"] for r in response.json()["results"]]


def test_batch_create(client):
    add(client)
    response = client.post("/vehicle/batch", json=[
        {**VEHICLE, "vin": A1},
        {**VEHICLE, "vin": VIN.lower()},
        {**VEHICLE, "vin": B2, "horse_power": "x"},
    ])
    assert statuses(response) == [201, 422, 422]
    results = response.json()["results"]
    assert results[0]["vehicle"] == {**VEHICLE, "vin": A1}
    assert results[2]["errors"] == ["horse_power: Input should be a valid integer"]
    assert vins(client.get("/vehicle")) == [VIN, A1]


def test_batch_update(client):
    add(client)
    response = client.put("/vehicle/batch", json=[
        {**VEHICLE, "horse_power": 300},
        {**VEHICLE, "vin": A1},
        {**VEHICLE, "model_year": 1885},
    ])
    assert statuses(response) == [200, 404, 422]
    assert response.json()["results"][0]["vehicle"]["horse_power"] == 300
    assert client.get(f"/vehicle/{VIN}").json()["horse_power"] == 300
    assert vins(client.get("/vehicle")) == [VIN]


def test_batch_delete(client):
    add(client)
    add(client, vin=A1)
    response = client.request("DELETE", "/vehicle/batch", json=[VIN.lower(), B2])
    assert statuses(response) == [204, 404]
    assert vins(client.get("/vehicle")) == [A1]


@pytest.mark.parametrize("method, body, status", [
    ("POST", [VIN] * 100, 207),
    ("POST", [VIN] * 101, 413),
    ("POST", VIN, 400),       # not a list
    ("DELETE", [5], 422),     # not a list of VIN strings
])
def test_batch_body_limits(client, method, body, status):
    assert client.request(method, "/vehicle/batch", json=body).status_code == status


# --- Authentication and authorization -------------------------------------------------

READ_REQUESTS = [
    ("GET", "/vehicle", None),
    ("GET", f"/vehicle/{VIN}", None),
]
WRITE_REQUESTS = [
    ("POST", "/vehicle", {**VEHICLE, "vin": A1}),
    ("PUT", f"/vehicle/{VIN}", {**VEHICLE, "horse_power": 999}),
    ("DELETE", f"/vehicle/{VIN}", None),
    ("POST", "/vehicle/batch", [{**VEHICLE, "vin": A1}]),
    ("PUT", "/vehicle/batch", [{**VEHICLE, "horse_power": 999}]),
    ("DELETE", "/vehicle/batch", [VIN]),
]


def assert_unchanged(client):
    """Assert the only stored vehicle is the original VEHICLE."""
    assert client.get("/vehicle").json() == [VEHICLE]


@pytest.mark.parametrize("method, url, body", READ_REQUESTS + WRITE_REQUESTS)
@pytest.mark.parametrize("authorization, message", [
    ("", "API key required"),
    ("Bearer wrong-key", "Invalid API key"),
])
def test_request_without_valid_key_returns_401(client, method, url, body, authorization, message):
    add(client)
    response = client.request(method, url, json=body, headers={"Authorization": authorization})
    assert (response.status_code, response.json()) == (401, {"errors": [message]})
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert_unchanged(client)


@pytest.mark.parametrize("method, url, body", WRITE_REQUESTS)
def test_reader_cannot_write(client, method, url, body):
    add(client)
    response = client.request(method, url, json=body, headers=make_key("reader"))
    assert (response.status_code, response.json()) == (403, {"errors": ["Write access required"]})
    assert_unchanged(client)


@pytest.mark.parametrize("method, url, body", READ_REQUESTS)
def test_reader_can_read(client, method, url, body):
    add(client)
    assert client.request(method, url, json=body, headers=make_key("reader")).status_code == 200


# --- Errors, concurrency, health ------------------------------------------------------


def test_framework_errors_use_standard_format(client):
    response = client.get("/nope")
    assert (response.status_code, response.json()) == (404, {"errors": ["Not Found"]})

    response = client.patch(f"/vehicle/{VIN}", json=VEHICLE)
    assert (response.status_code, response.json()) == (405, {"errors": ["Method Not Allowed"]})
    assert response.headers["Allow"] == "DELETE, GET, PUT"


def test_health_reports_database_failure(tmp_path, monkeypatch):
    db_file = tmp_path / "test.db"
    monkeypatch.setattr(database, "DB_PATH", str(db_file))
    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.get("/health").json() == {"status": "ok"}

        db_file.write_bytes(b"not a database" * 100)
        response = client.get("/health")
    assert (response.status_code, response.json()) == (500, {"errors": ["Internal server error"]})


def test_concurrent_requests_do_not_fail(client):
    with ThreadPoolExecutor(max_workers=10) as pool:
        statuses = list(pool.map(lambda _: client.post("/vehicle", json=VEHICLE).status_code, range(20)))
    assert sorted(statuses) == [201] + [422] * 19

    with ThreadPoolExecutor(max_workers=10) as pool:
        statuses = list(pool.map(lambda _: client.put(f"/vehicle/{VIN}", json=VEHICLE).status_code, range(20)))
    assert statuses == [200] * 20


# --- Rate limiting ---------------------------------------------------------------------


def test_rate_limit(client, monkeypatch):
    monkeypatch.setattr(rate_limit, "LIMIT", 3)
    assert [client.get("/vehicle").status_code for _ in range(3)] == [200, 200, 200]

    response = client.get("/vehicle")
    assert (response.status_code, response.json()) == (429, {"errors": ["Rate limit exceeded"]})
    assert response.headers["Retry-After"] == "60"  # the first request leaves the window in 60 s
    assert client.get("/health").status_code == 200  # exempt
