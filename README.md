# Vehicle API

A CRUD service for vehicles, built with FastAPI and SQLite. Requires Python 3.11+.

## Scope

The spec asked for a vehicle store keyed by a unique, case-insensitive VIN, with `GET`/`POST /vehicle` and `GET`/`PUT`/`DELETE /vehicle/{vin}`. Unparseable bodies had to return 400 and invalid ones 422. It also had to build and run on Unix, with tests that run from the command line, and come with this README.

On top of that I added API-key auth with reader and writer roles, filtering, sorting and pagination on `GET /vehicle`, batch create/update/delete, per-client rate limiting, a `/health` endpoint, one error format for every response, and CI on GitHub Actions.

## Running it

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python create_key.py me writer    # prints an API key
uvicorn main:app --reload
```

The API runs on `http://localhost:8000`, with interactive docs at `/docs` (use **Authorize** to enter your key). Data lives in `vehicles.db`; delete the file to start over.

```bash
curl -X POST http://localhost:8000/vehicle \
  -H "Authorization: Bearer <key>" \
  -H "Content-Type: application/json" \
  -d '{"vin":"1HGCM82633A004352","manufacturer_name":"Honda","description":"Sedan","horse_power":158,"model_name":"Civic","model_year":2024,"purchase_price":"23950.10","fuel_type":"gasoline"}'
```

## Tests

```bash
pytest -q
```

Each test gets its own SQLite file and talks to the app over HTTP, so routing, auth and the database all run for real. The validation tests check the exact limits (`model_year` 1885 fails, 1886 passes). CI runs the suite on Python 3.11 and 3.14.

Not tested: the rate limiter's sliding window and idle-client cleanup (they'd need a fake clock), two writes to the same vehicle overlapping, and sorting by anything other than price.

## Endpoints

| Method | Path | Key needed | Success | Errors |
|---|---|---|---|---|
| `GET` | `/vehicle` | reader | `200` list | `422` |
| `POST` | `/vehicle` | writer | `201` vehicle | `400`, `422` |
| `GET` | `/vehicle/{vin}` | reader | `200` vehicle | `404` |
| `PUT` | `/vehicle/{vin}` | writer | `200` vehicle | `400`, `404`, `422` |
| `DELETE` | `/vehicle/{vin}` | writer | `204` | `404` |
| `POST` | `/vehicle/batch` | writer | `207` | `400`, `413` |
| `PUT` | `/vehicle/batch` | writer | `207` | `400`, `413` |
| `DELETE` | `/vehicle/batch` | writer | `207` | `400`, `413`, `422` |
| `GET` | `/health` | none | `200` | |

Without a valid key you get `401`; a reader key on a write endpoint gets `403`. Any endpoint can also return `429` or `500`.

### Vehicles

```json
{
  "vin": "1HGCM82633A004352",
  "manufacturer_name": "Honda",
  "description": "Sedan",
  "horse_power": 158,
  "model_name": "Civic",
  "model_year": 2024,
  "purchase_price": "23950.10",
  "fuel_type": "gasoline"
}
```

Every field is required and unknown fields are rejected.

| Field | Rule |
|---|---|
| `vin` | 17 letters/digits, unique, case-insensitive |
| `horse_power` | integer, 1–10,000 |
| `model_year` | integer, 1886–2100 |
| `purchase_price` | 0–9,999,999,999.99, max 2 decimal places |
| `description` | 1–1000 characters |
| other text | 1–100 characters (`fuel_type` 1–50) |

Text is trimmed. Integers have to be real JSON numbers (`"158"` and `158.5` are rejected). The price can be sent as a string or a number and always comes back as a string with two decimals.

### Listing

`GET /vehicle` returns everything by default. You can filter on `manufacturer_name`, `model_name`, `fuel_type` and `model_year` (exact match, ignoring case for text), sort by `vin`, `manufacturer_name`, `model_year`, `horse_power` or `purchase_price` with `order=asc|desc`, and page with `limit` (up to 1000) and `offset`. For example: `GET /vehicle?manufacturer_name=honda&sort=purchase_price&order=desc&limit=20`

### Batch

`POST` and `PUT /vehicle/batch` take a list of vehicles; `DELETE /vehicle/batch` takes a list of VINs. Up to 100 items. Each item is handled on its own, so one failure doesn't roll back the rest, and the `207` response has one result per item:

```json
{
  "results": [
    {"status": 200, "vehicle": {"vin": "1FTFW1E50NFA00001", "...": "..."}},
    {"status": 404, "errors": ["Vehicle 1FTFW1E50NFA00002 not found"]}
  ]
}
```

A body that isn't a list gets `400`, and more than 100 items gets `413`.

### Errors

All errors look like this, including 404s for unknown routes and 500s:

```json
{"errors": ["horse_power: Input should be a valid integer"]}
```

A body that can't be used at all (bad JSON, empty, wrong content type, or not an object) gets `400`. A body that is an object but has invalid fields gets `422` with every problem listed, and so does a duplicate VIN or a body VIN that doesn't match the URL. A `405` comes with an `Allow` header, and a `429` with `Retry-After`.

## Auth

Send a key as `Authorization: Bearer <key>`. Keys are made with `python create_key.py <name> <reader|writer>` and shown once; the database only keeps a SHA-256 hash. Readers can only `GET`, writers can do everything.

The checks are two FastAPI dependencies in `auth.py`: `current_client` (is the key valid? otherwise `401`) and `require_writer` (is it a writer key? otherwise `403`). Each endpoint takes the one it needs as a parameter.

## Rate limiting

Each IP gets 100 requests per rolling 60 seconds (`/health` is exempt). For each client I keep the timestamps of its last 100 requests in a fixed-size deque, so checking a request is just comparing against the oldest one. Clients that have gone quiet are dropped.

This is in memory, so it only works for a single process. With more servers it would need Redis or a limit at the proxy, and behind a proxy you'd also have to trust `X-Forwarded-For` to see real client IPs.

## Design notes

The VIN is the primary key. It's already unique and every endpoint uses it, so a separate ID column wouldn't add anything, and the database treats it as case-insensitive (`COLLATE NOCASE`). PUT replaces the whole record and can't change the VIN. A duplicate VIN returns 422 because the spec uses 422 for validation failures, though 409 would also be reasonable.

Prices are stored as integer cents, since SQLite has no exact decimal type and storing `23950.10` as a number risks float rounding. Create and update read the row back before committing, so a request running at the same time can't change it before the response goes out.

I used plain SQL instead of an ORM. The statements are built by small helpers from a fixed list of column names, and every value is passed as a parameter. I left out user accounts, PATCH, ETag-based conflict detection, Docker and Postgres.

## Layout

| File | What it does |
|---|---|
| `main.py` | creates the app and wires everything up |
| `routes.py` | endpoints and error handling |
| `services.py` | business logic and SQL |
| `models.py` | request and response models |
| `database.py` | schema and connections |
| `auth.py` | API keys and auth checks |
| `rate_limit.py` | rate limiting middleware |
| `create_key.py` | script to create an API key |
| `test_api.py` | tests |
