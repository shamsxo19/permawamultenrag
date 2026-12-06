"""Can Python talk to Postgres, with both logins?

Run from the project root:
    python -m scripts.check_connection
"""

from app.db import get_admin_connection, get_connection

TABLES = ["tenants", "users", "roles", "user_roles", "documents", "document_roles", "document_chunks"]


def main() -> None:
    with get_admin_connection() as conn:
        version, database, user = conn.execute("SELECT version(), current_database(), current_user").fetchone()
        print(f"Admin login: connected to '{database}' as '{user}'")
        print(version.split(",")[0])
        ext = conn.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'").fetchone()
        print(f"pgvector: {ext[0] if ext else 'NOT INSTALLED'}")
        print("Rows visible to the admin login (bypasses RLS):")
        for table in TABLES:
            # Table names come from the fixed list above, never from user input.
            print(f"  {table:<16} {conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0]}")

    with get_connection() as conn:
        print(f"\nApp login: connected as '{conn.execute('SELECT current_user').fetchone()[0]}'")
        print("Rows visible to the app login with no user context (RLS should hide everything):")
        for table in TABLES:
            print(f"  {table:<16} {conn.execute(f'SELECT count(*) FROM {table}').fetchone()[0]}")


if __name__ == "__main__":
    main()
