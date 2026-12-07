import hashlib
import secrets
import sqlite3

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.exceptions import HTTPException

from database import get_db
from models import Client

ROLES = ("reader", "writer")

# Reads the "Authorization: Bearer <key>" header. auto_error=False returns None
# when the header is missing, so current_client can raise its own 401.
_bearer = HTTPBearer(auto_error=False)


# --- Keys -----------------------------------------------------------------------------


def _hash(key: str) -> str:
    """Return the SHA-256 hex digest of a key.

    Only hashes are stored, so a copy of the database does not reveal any key.
    Keys are long random strings, so a fast hash is enough; passwords would need
    a slow hash such as bcrypt.
    """
    return hashlib.sha256(key.encode()).hexdigest()


def create_key(conn: sqlite3.Connection, name: str, role: str) -> str:
    """Store a new API key with the given role and return it."""
    key = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO api_key (key_hash, name, role) VALUES (:key_hash, :name, :role)",
        {"key_hash": _hash(key), "name": name, "role": role},
    )
    conn.commit()
    return key


# --- Dependencies ---------------------------------------------------------------------
# Endpoints take these as parameters; FastAPI runs them before the endpoint body.


def current_client(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: sqlite3.Connection = Depends(get_db),
) -> Client:
    """Authentication: return the client that owns the request's API key, or raise 401."""
    if credentials is None:
        raise _unauthorized("API key required")
    row = db.execute(
        "SELECT name, role FROM api_key WHERE key_hash = :key_hash",
        {"key_hash": _hash(credentials.credentials)},
    ).fetchone()
    if row is None:
        raise _unauthorized("Invalid API key")
    return Client(name=row["name"], role=row["role"])


def require_writer(client: Client = Depends(current_client)) -> Client:
    """Authorization: raise 403 unless the client may change vehicles."""
    if client.role != "writer":
        raise HTTPException(status_code=403, detail="Write access required")
    return client


def _unauthorized(message: str) -> HTTPException:
    """Build a 401 that tells the client to send a bearer token."""
    return HTTPException(status_code=401, detail=message, headers={"WWW-Authenticate": "Bearer"})
