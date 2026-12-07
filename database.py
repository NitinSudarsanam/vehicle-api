import sqlite3
from pathlib import Path

DB_PATH = str(Path(__file__).with_name("vehicles.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS vehicle (
    vin                  TEXT    PRIMARY KEY NOT NULL COLLATE NOCASE,
    manufacturer_name    TEXT    NOT NULL,
    description          TEXT    NOT NULL,
    horse_power          INTEGER NOT NULL,
    model_name           TEXT    NOT NULL,
    model_year           INTEGER NOT NULL,
    purchase_price_cents INTEGER NOT NULL,
    fuel_type            TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS api_key (
    key_hash TEXT PRIMARY KEY NOT NULL,
    name     TEXT NOT NULL,
    role     TEXT NOT NULL CHECK (role IN ('reader', 'writer'))
);
"""


def get_db():
    """Yield a database connection for one request."""
    # FastAPI may open, use and close the connection on different worker threads.
    # Each connection still serves only one request, so cross-thread use is safe.
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def init_db() -> None:
    """Create the tables if missing."""
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(SCHEMA)
    conn.close()
