"""Give the demo users real argon2 password hashes, add one Admin per tenant,
and make sure JWT_SECRET exists.

Run from the project root:
    python -m scripts.seed_auth

Secrets are generated into .env (gitignored) and never printed:
  JWT_SECRET          signs login tokens
  DEMO_USER_PASSWORD  the password of every demo account (dev/demo only)
"""

import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

from app.auth import hash_password
from app.db import get_admin_connection

ENV = Path(".env")
ADMINS = {"Company A": "admin@companya.com", "Company B": "admin@companyb.com"}


def ensure_env(name: str, value_factory) -> str:
    load_dotenv(override=True)
    value = os.getenv(name)
    if not value:
        value = value_factory()
        with ENV.open("a", encoding="utf-8") as f:
            f.write(f"{name}={value}\n")
        print(f"Generated {name} and saved it to .env")
    return value


def main() -> None:
    ensure_env("JWT_SECRET", lambda: secrets.token_urlsafe(48))
    password = ensure_env("DEMO_USER_PASSWORD", lambda: secrets.token_urlsafe(12))

    with get_admin_connection() as conn:
        tenant_ids = dict(conn.execute("SELECT name, id FROM tenants").fetchall())
        for tenant, email in ADMINS.items():
            conn.execute(
                """
                INSERT INTO users (email, password_hash, tenant_id) VALUES (%s, 'placeholder', %s)
                ON CONFLICT (tenant_id, email) DO NOTHING
                """,
                (email, tenant_ids[tenant]),
            )
            conn.execute(
                """
                INSERT INTO user_roles (user_id, role_id, tenant_id)
                SELECT u.id, r.id, u.tenant_id
                FROM users u JOIN roles r ON r.tenant_id = u.tenant_id AND r.name = 'Admin'
                WHERE u.email = %s AND u.tenant_id = %s
                ON CONFLICT DO NOTHING
                """,
                (email, tenant_ids[tenant]),
            )

        # Every demo user gets a fresh hash (different salt each time).
        users = conn.execute("SELECT id FROM users ORDER BY id").fetchall()
        for (user_id,) in users:
            conn.execute("UPDATE users SET password_hash = %s WHERE id = %s", (hash_password(password), user_id))

        print("\nDemo accounts (password is DEMO_USER_PASSWORD in .env):")
        for email, slug, roles in conn.execute(
            """
            SELECT u.email, t.slug, string_agg(r.name, ', ' ORDER BY r.name)
            FROM users u JOIN tenants t ON t.id = u.tenant_id
            LEFT JOIN user_roles ur ON ur.user_id = u.id
            LEFT JOIN roles r ON r.id = ur.role_id
            GROUP BY u.id, u.email, t.slug ORDER BY u.id
            """
        ):
            print(f"  {slug:<10} {email:<26} {roles}")


if __name__ == "__main__":
    main()
