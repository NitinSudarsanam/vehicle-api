"""Create an API key: python create_key.py <name> <reader|writer>"""

import sqlite3
import sys

from auth import ROLES, create_key
from database import DB_PATH, init_db


def main() -> None:
    """Create a key from the command-line arguments and print it."""
    if len(sys.argv) != 3 or sys.argv[2] not in ROLES:
        sys.exit("Usage: python create_key.py <name> <reader|writer>")
    name, role = sys.argv[1], sys.argv[2]

    init_db()
    conn = sqlite3.connect(DB_PATH)
    try:
        key = create_key(conn, name, role)
    finally:
        conn.close()

    print(f"API key for {name} ({role}): {key}")
    print("Only a hash is stored, so this key cannot be shown again.")


if __name__ == "__main__":
    main()
