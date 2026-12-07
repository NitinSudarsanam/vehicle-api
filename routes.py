import sqlite3

from fastapi import APIRouter, Depends, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

import services
from database import get_db
from models import Vehicle

router = APIRouter()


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
    return JSONResponse(status_code=exc.status_code, content={"errors": [exc.detail]}, headers=exc.headers)


async def server_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Return unexpected errors in the standard format."""
    return JSONResponse(status_code=500, content={"errors": ["Internal server error"]})


# --- Vehicle endpoints ----------------------------------------------------------------


@router.get("/vehicle")
def list_vehicles(db: sqlite3.Connection = Depends(get_db)) -> list[Vehicle]:
    """List all vehicles."""
    return services.list_vehicles(db)


@router.post("/vehicle", status_code=201)
def create_vehicle(
    vehicle: Vehicle,
    db: sqlite3.Connection = Depends(get_db),
) -> Vehicle:
    """Create a vehicle."""
    return services.create_vehicle(db, vehicle)


@router.get("/vehicle/{vin}")
def get_vehicle(
    vin: str,
    db: sqlite3.Connection = Depends(get_db),
) -> Vehicle:
    """Get a vehicle by VIN."""
    return services.get_vehicle(db, vin)


@router.put("/vehicle/{vin}")
def update_vehicle(
    vin: str,
    vehicle: Vehicle,
    db: sqlite3.Connection = Depends(get_db),
) -> Vehicle:
    """Replace a vehicle by VIN."""
    return services.update_vehicle(db, vin, vehicle)


@router.delete("/vehicle/{vin}", status_code=204)
def delete_vehicle(
    vin: str,
    db: sqlite3.Connection = Depends(get_db),
) -> Response:
    """Delete a vehicle by VIN."""
    services.delete_vehicle(db, vin)
    return Response(status_code=204)
