"""Phase 6 check: can Python talk to Postgres?

Run from the project root:
    python -m scripts.check_connection
"""

from app.db import get_connection


def main() -> None:
    with get_connection() as conn:
        with conn.cursor() as cur:
            # 1. Basic round trip: which server and database are we on?
            cur.execute("SELECT version(), current_database(), current_user")
            version, database, user = cur.fetchone()
            print(f"Connected to database '{database}' as '{user}'")
            print(version.split(",")[0])

            # 2. Is pgvector installed?
            cur.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            row = cur.fetchone()
            print(f"pgvector: {row[0] if row else 'NOT INSTALLED'}")

            # 3. Row counts per table, to confirm the seed data is there.
            for table in ["tenants", "users", "roles", "user_roles", "documents", "document_roles"]:
                # Table names come from our own fixed list above, never from user input,
                # so building this one string is safe. Values (not identifiers) always use %s.
                cur.execute(f"SELECT count(*) FROM {table}")
                print(f"  {table:<15} {cur.fetchone()[0]} rows")

            # 4. A parameterized query: look up one user's tenant.
            email = "hr@companya.com"
            cur.execute(
                """
                SELECT u.id, t.name
                FROM users u
                JOIN tenants t ON t.id = u.tenant_id
                WHERE u.email = %s
                """,
                (email,),
            )
            user_id, tenant = cur.fetchone()
            print(f"{email} is user {user_id} in {tenant}")


if __name__ == "__main__":
    main()
