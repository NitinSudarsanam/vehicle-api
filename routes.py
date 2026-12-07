import sqlite3
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException
from starlette.routing import Match

import services
from auth import current_client, require_writer
from database import get_db
from models import Client, Vehicle, VehicleQuery

router = APIRouter()

# Every vehicle endpoint takes a `client` parameter that enforces access:
# Depends(current_client) accepts any valid API key (reads), and
# Depends(require_writer) accepts only writer keys (writes).


# --- Error handling -------------------------------------------------------------------
# Handlers are registered on the app in main.py.

STATUS = {
    services.VehicleNotFound: 404,
    services.VehicleConflict: 422,
}


def _messages(errors: list[dict]) -> list[str]:
    """Format validation errors as "field: message" strings.

    Each error's "loc" is the path to the problem, e.g. ("body", "horse_power").
    The last part is the field name.
    """
    messages = []
    for error in errors:
        location = error["loc"]
        if location:
            field = location[-1]
            messages.append(f"{field}: {error['msg']}")
        else:
            messages.append(error["msg"])
    return messages


def _is_whole_body_error(error: dict) -> bool:
    """Return True if the error means the body as a whole is unusable.

    FastAPI describes each validation error with:
      "type": what went wrong, e.g. "json_invalid", "missing", "int_type"
      "loc":  where it went wrong, e.g. ("body", "horse_power") for one field,
              or just ("body",) when the problem is the body itself
    """
    if error["type"] == "json_invalid":
        return True  # not JSON at all, e.g. {bad
    location = tuple(error["loc"])
    return location == ("body",)  # JSON, but not an object, e.g. [] or null


def _allowed_methods(request: Request) -> str:
    """Return every method our routes support for the request's path, e.g. "DELETE, GET, PUT"."""
    methods = set()
    for route in router.routes:
        match, _ = route.matches(request.scope)
        if match == Match.PARTIAL:  # the path matches but the method does not
            methods.update(route.methods)
    return ", ".join(sorted(methods))


async def service_error_handler(request: Request, exc: services.ServiceError) -> JSONResponse:
    """Map service errors to HTTP responses."""
    return JSONResponse(status_code=STATUS[type(exc)], content={"errors": [str(exc)]})


async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Return 400 for unparseable bodies and 422 for invalid fields."""
    errors = exc.errors()
    for error in errors:
        if _is_whole_body_error(error):
            return JSONResponse(status_code=400, content={"errors": ["Request body is not valid JSON of the expected shape"]})
    return JSONResponse(status_code=422, content={"errors": _messages(errors)})


async def http_error_handler(request: Request, exc: HTTPException) -> JSONResponse:
    """Return framework errors such as unknown routes in the standard format."""
    headers = exc.headers
    if exc.status_code == 405:
        # Starlette lists only the first matching route's methods; list all of them.
        headers = {"Allow": _allowed_methods(request)}
    return JSONResponse(status_code=exc.status_code, content={"errors": [exc.detail]}, headers=headers)


async def server_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Return unexpected errors in the standard format."""
    return JSONResponse(status_code=500, content={"errors": ["Internal server error"]})


# --- Batch endpoints ------------------------------------------------------------------
# Each item succeeds or fails on its own; the response lists one result per item.
# Declared before /vehicle/{vin} so that "batch" is never read as a VIN.

MAX_BATCH_SIZE = 100


@router.post("/vehicle/batch", status_code=207)
def create_vehicles(
    items: list[Any],
    db: sqlite3.Connection = Depends(get_db),
    client: Client = Depends(require_writer),
) -> dict:
    """Create several vehicles."""
    return _run_batch(db, items, _create_one)


@router.put("/vehicle/batch", status_code=207)
def update_vehicles(
    items: list[Any],
    db: sqlite3.Connection = Depends(get_db),
    client: Client = Depends(require_writer),
) -> dict:
    """Replace several vehicles, each matched by the VIN in its body."""
    return _run_batch(db, items, _update_one)


@router.delete("/vehicle/batch", status_code=207)
def delete_vehicles(
    vins: list[str],
    db: sqlite3.Connection = Depends(get_db),
    client: Client = Depends(require_writer),
) -> dict:
    """Delete several vehicles by VIN."""
    return _run_batch(db, vins, _delete_one)


def _run_batch(db: sqlite3.Connection, items: list, apply_one) -> dict:
    """Apply apply_one to every item and collect each item's status and result."""
    if len(items) > MAX_BATCH_SIZE:
        raise HTTPException(status_code=413, detail=f"Batch exceeds {MAX_BATCH_SIZE} items")
    results = []
    for item in items:
        try:
            results.append(apply_one(db, item))
        except ValidationError as exc:
            results.append({"status": 422, "errors": _messages(exc.errors())})
        except services.ServiceError as exc:
            results.append({"status": STATUS[type(exc)], "errors": [str(exc)]})
    return {"results": results}


def _create_one(db: sqlite3.Connection, item: Any) -> dict:
    """Validate and create one vehicle."""
    vehicle = Vehicle.model_validate(item)
    stored = services.create_vehicle(db, vehicle)
    return {"status": 201, "vehicle": stored.model_dump(mode="json")}


def _update_one(db: sqlite3.Connection, item: Any) -> dict:
    """Validate and replace one vehicle."""
    vehicle = Vehicle.model_validate(item)
    stored = services.update_vehicle(db, vehicle.vin, vehicle)
    return {"status": 200, "vehicle": stored.model_dump(mode="json")}


def _delete_one(db: sqlite3.Connection, vin: str) -> dict:
    """Delete one vehicle."""
    services.delete_vehicle(db, vin)
    return {"status": 204}


# --- Vehicle endpoints ----------------------------------------------------------------


@router.get("/vehicle")
def list_vehicles(
    query: Annotated[VehicleQuery, Query()],
    db: sqlite3.Connection = Depends(get_db),
    client: Client = Depends(current_client),
) -> list[Vehicle]:
    """List vehicles, with optional filters, sorting and pagination."""
    return services.list_vehicles(db, query)


@router.post("/vehicle", status_code=201)
def create_vehicle(
    vehicle: Vehicle,
    db: sqlite3.Connection = Depends(get_db),
    client: Client = Depends(require_writer),
) -> Vehicle:
    """Create a vehicle."""
    return services.create_vehicle(db, vehicle)


@router.get("/vehicle/{vin}")
def get_vehicle(
    vin: str,
    db: sqlite3.Connection = Depends(get_db),
    client: Client = Depends(current_client),
) -> Vehicle:
    """Get a vehicle by VIN."""
    return services.get_vehicle(db, vin)


@router.put("/vehicle/{vin}")
def update_vehicle(
    vin: str,
    vehicle: Vehicle,
    db: sqlite3.Connection = Depends(get_db),
    client: Client = Depends(require_writer),
) -> Vehicle:
    """Replace a vehicle by VIN."""
    return services.update_vehicle(db, vin, vehicle)


@router.delete("/vehicle/{vin}", status_code=204)
def delete_vehicle(
    vin: str,
    db: sqlite3.Connection = Depends(get_db),
    client: Client = Depends(require_writer),
) -> Response:
    """Delete a vehicle by VIN."""
    services.delete_vehicle(db, vin)
    return Response(status_code=204)


# --- Health ---------------------------------------------------------------------------


@router.get("/health")
def health(db: sqlite3.Connection = Depends(get_db)) -> dict:
    """Report service and database status."""
    db.execute("SELECT 1 FROM vehicle LIMIT 1")
    return {"status": "ok"}
