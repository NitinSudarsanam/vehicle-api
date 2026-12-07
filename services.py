import sqlite3
from decimal import Decimal

from models import Vehicle, VehicleQuery


# --- Errors ---------------------------------------------------------------------------


class ServiceError(Exception):
    """Base class for service errors."""


class VehicleNotFound(ServiceError):
    """Vehicle with the given VIN does not exist."""


class VehicleConflict(ServiceError):
    """Vehicle data conflicts with stored data or the request URL."""


# --- SQL ------------------------------------------------------------------------------
# Only the fixed names below are formatted into SQL; every value is passed
# separately as a named parameter (:column).

COLUMNS = (
    "vin", "manufacturer_name", "description", "horse_power",
    "model_name", "model_year", "purchase_price_cents", "fuel_type",
)

# Listing: sortable fields (API name -> column) and optional filters.
SORT_COLUMNS = {
    "vin": "vin",
    "manufacturer_name": "manufacturer_name",
    "model_year": "model_year",
    "horse_power": "horse_power",
    "purchase_price": "purchase_price_cents",
}
TEXT_FILTERS = ("manufacturer_name", "model_name", "fuel_type")  # matched ignoring case
NUMBER_FILTERS = ("model_year",)


def _insert_sql(columns: tuple[str, ...]) -> str:
    """Build an INSERT with one named parameter per column."""
    names = ", ".join(columns)
    params = ", ".join(f":{c}" for c in columns)
    return f"INSERT INTO vehicle ({names}) VALUES ({params})"


def _select_sql(columns: tuple[str, ...], key: str) -> str:
    """Build a SELECT of every column for the row matching key."""
    names = ", ".join(columns)
    return f"SELECT {names} FROM vehicle WHERE {key} = :{key}"


def _update_sql(columns: tuple[str, ...], key: str) -> str:
    """Build an UPDATE that sets every column except key, matching rows on key."""
    assignments = ", ".join(f"{c} = :{c}" for c in columns if c != key)
    return f"UPDATE vehicle SET {assignments} WHERE {key} = :{key}"


def _delete_sql(key: str) -> str:
    """Build a DELETE for the row matching key."""
    return f"DELETE FROM vehicle WHERE {key} = :{key}"


def _list_sql(columns: tuple[str, ...], order_by: str) -> str:
    """Build a SELECT with optional filters, a sort order and paging.

    Each filter is skipped when its parameter is NULL, so one statement
    handles every combination of filters.
    """
    conditions = []
    for c in TEXT_FILTERS:
        conditions.append(f"(:{c} IS NULL OR {c} = :{c} COLLATE NOCASE)")
    for c in NUMBER_FILTERS:
        conditions.append(f"(:{c} IS NULL OR {c} = :{c})")
    names = ", ".join(columns)
    where = " AND ".join(conditions)
    # vin breaks ties, so rows with equal sort values always come back in the same order.
    return f"SELECT {names} FROM vehicle WHERE {where} ORDER BY {order_by}, vin LIMIT :limit OFFSET :offset"


INSERT_VEHICLE = _insert_sql(COLUMNS)
SELECT_VEHICLE = _select_sql(COLUMNS, key="vin")
UPDATE_VEHICLE = _update_sql(COLUMNS, key="vin")
DELETE_VEHICLE = _delete_sql(key="vin")


# --- Helpers --------------------------------------------------------------------------


def _to_params(vehicle: Vehicle) -> dict:
    """Convert a vehicle to query parameters, with the price in cents."""
    params = vehicle.model_dump()
    price = params.pop("purchase_price")  # Decimal("23950.10")
    params["purchase_price_cents"] = int(price * 100)  # 2395010
    return params


def _to_vehicle(row: sqlite3.Row) -> Vehicle:
    """Convert a database row to a vehicle, with the price in currency units."""
    data = dict(row)
    cents = data.pop("purchase_price_cents")  # 2395010
    data["purchase_price"] = Decimal(cents).scaleb(-2)  # Decimal("23950.10"), always 2 decimals
    return Vehicle(**data)


def _same_vin(url_vin: str, body_vin: str) -> bool:
    """Compare two VINs ignoring case, the way SQLite's COLLATE NOCASE does."""
    if not url_vin.isascii():
        # Valid VINs are ASCII.
        return False
    return url_vin.lower() == body_vin.lower()


# --- Operations -----------------------------------------------------------------------


def list_vehicles(conn: sqlite3.Connection, query: VehicleQuery) -> list[Vehicle]:
    """Return vehicles matching the query filters, sorted and paginated."""
    params = query.model_dump()
    if query.limit is None:
        params["limit"] = -1  # SQLite reads LIMIT -1 as "no limit"

    column = SORT_COLUMNS[query.sort]
    direction = "DESC" if query.order == "desc" else "ASC"
    sql = _list_sql(COLUMNS, order_by=f"{column} {direction}")

    rows = conn.execute(sql, params).fetchall()
    return [_to_vehicle(row) for row in rows]


def get_vehicle(conn: sqlite3.Connection, vin: str) -> Vehicle:
    """Return one vehicle by VIN."""
    row = conn.execute(SELECT_VEHICLE, {"vin": vin}).fetchone()
    if row is None:
        raise VehicleNotFound(f"Vehicle {vin} not found")
    return _to_vehicle(row)


def create_vehicle(conn: sqlite3.Connection, vehicle: Vehicle) -> Vehicle:
    """Insert a vehicle and return the stored record."""
    try:
        conn.execute(INSERT_VEHICLE, _to_params(vehicle))
    except sqlite3.IntegrityError as error:
        is_duplicate = "UNIQUE" in str(error)
        if not is_duplicate:
            raise  # some other constraint failed: a real bug, let it become a 500
        raise VehicleConflict(f"Vehicle {vehicle.vin} already exists") from None
    # Read back before committing: until the commit, this connection holds SQLite's
    # write lock, so no other request can change or delete the row in between.
    stored = get_vehicle(conn, vehicle.vin)
    conn.commit()
    return stored


def update_vehicle(conn: sqlite3.Connection, vin: str, vehicle: Vehicle) -> Vehicle:
    """Replace all fields of an existing vehicle and return the stored record."""
    if not _same_vin(vin, vehicle.vin):
        raise VehicleConflict(f"VIN {vehicle.vin} in body does not match VIN {vin} in URL")
    conn.execute(UPDATE_VEHICLE, _to_params(vehicle))
    stored = get_vehicle(conn, vin)  # raises VehicleNotFound if no row matched
    conn.commit()
    return stored


def delete_vehicle(conn: sqlite3.Connection, vin: str) -> None:
    """Delete a vehicle by VIN."""
    cursor = conn.execute(DELETE_VEHICLE, {"vin": vin})
    if cursor.rowcount == 0:
        raise VehicleNotFound(f"Vehicle {vin} not found")
    conn.commit()
