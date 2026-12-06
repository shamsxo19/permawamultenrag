"""Give the restricted rag_app login a password and allow it to log in.

Run once, after db/04_row_level_security.sql:
    python -m scripts.setup_app_role

If .env has no APP_DB_PASSWORD yet, a strong random one is generated and
written to .env (which is gitignored). The password is never printed.
"""

import os
import secrets
from pathlib import Path

from dotenv import load_dotenv
from psycopg import sql

from app.db import get_admin_connection

ENV = Path(".env")


def main() -> None:
    load_dotenv()
    if not os.getenv("APP_DB_PASSWORD"):
        password = secrets.token_urlsafe(24)
        with ENV.open("a", encoding="utf-8") as f:
            f.write(f"\nAPP_DB_USER=rag_app\nAPP_DB_PASSWORD={password}\n")
        print("Generated a new password for rag_app and saved it to .env")
    else:
        password = os.environ["APP_DB_PASSWORD"]
        print("Using APP_DB_PASSWORD from .env")

    with get_admin_connection() as conn:
        # Role names and passwords can't be %s parameters in ALTER ROLE, so we
        # build the statement with psycopg.sql, which quotes them safely.
        conn.execute(sql.SQL("ALTER ROLE rag_app WITH LOGIN PASSWORD {}").format(sql.Literal(password)))
        row = conn.execute(
            "SELECT rolcanlogin, rolsuper, rolbypassrls FROM pg_roles WHERE rolname = 'rag_app'"
        ).fetchone()
    print(f"rag_app: can_login={row[0]} superuser={row[1]} bypass_rls={row[2]}")


if __name__ == "__main__":
    main()
