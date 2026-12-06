"""Database connection helper.

Every other module gets a Postgres connection from here, so the connection
settings live in exactly one place. Settings are read from the .env file
(gitignored), never hard-coded in source.
"""

import os

import psycopg
from dotenv import load_dotenv

# Read .env from the project root into environment variables.
load_dotenv()


def _required(name: str) -> str:
    """Return an environment variable, or fail loudly if it's missing."""
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Missing setting {name}. Copy .env.example to .env and fill it in.")
    return value


def get_connection() -> psycopg.Connection:
    """Open a new connection to the permission_rag database.

    Use it with `with get_connection() as conn:` so the connection is closed
    and the transaction is committed (or rolled back on error) automatically.
    """
    return psycopg.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=int(os.getenv("POSTGRES_PORT", "5432")),
        dbname=_required("POSTGRES_DB"),
        user=_required("POSTGRES_USER"),
        password=_required("POSTGRES_PASSWORD"),
    )
