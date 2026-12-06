"""Database connection helpers.

There are two logins, on purpose:

* get_connection()        -> rag_app, the restricted login the application uses.
                             Not a superuser, owns no tables, so Row-Level
                             Security applies to every query it runs.
* get_admin_connection()  -> rag_user, the superuser/owner. Only for migrations,
                             bulk loading and test harnesses. Bypasses RLS, so
                             the application must never use it to serve users.

Settings come from the .env file (gitignored), never from source code.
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


def _connect(user: str, password: str, autocommit: bool) -> psycopg.Connection:
    return psycopg.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=int(os.getenv("POSTGRES_PORT", "5432")),
        dbname=_required("POSTGRES_DB"),
        user=user,
        password=password,
        autocommit=autocommit,
    )


def get_connection() -> psycopg.Connection:
    """Connection for the application, as the restricted rag_app login.

    autocommit=True means nothing runs in a hidden, long-lived transaction:
    every unit of work is an explicit `with conn.transaction():` block (see
    app/security.py), so the tenant context set inside it ends with it.
    """
    return _connect(_required("APP_DB_USER"), _required("APP_DB_PASSWORD"), autocommit=True)


def get_admin_connection() -> psycopg.Connection:
    """Owner/superuser connection. Migrations, bulk loads and tests only.

    Use as `with get_admin_connection() as conn:`; the transaction commits when
    the block ends (or rolls back on error).
    """
    return _connect(_required("POSTGRES_USER"), _required("POSTGRES_PASSWORD"), autocommit=False)
