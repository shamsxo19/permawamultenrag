"""One command from a fresh clone to a working system.

Run from the project root:
    python -m scripts.setup

What it does, in order (safe to run again; every step skips work already done):
  1. Creates .env from .env.example if it doesn't exist, filling in random
     secrets: the Postgres password, rag_app's password, JWT_SECRET and the
     demo-user password. Secrets are written to .env only, never printed.
  2. Starts Postgres with docker compose and waits until it is healthy. On a
     fresh volume Postgres applies every file in db/ by itself first.
  3. Enables the rag_app login, gives the demo users real argon2 hashes,
     embeds the seed documents, generates the 500-document dataset and loads
     it (chunked and embedded).
  4. Prints a connection check for both logins.
"""

import re
import secrets
import subprocess
import sys
import time
from pathlib import Path

ENV = Path(".env")
EXAMPLE = Path(".env.example")
DATASET = Path("data/generated/synthetic_docs.json")

# .env key -> how to generate it when it's empty.
SECRETS = {
    "POSTGRES_PASSWORD": lambda: secrets.token_urlsafe(24),
    "APP_DB_PASSWORD": lambda: secrets.token_urlsafe(24),
    "JWT_SECRET": lambda: secrets.token_urlsafe(48),
    "DEMO_USER_PASSWORD": lambda: secrets.token_urlsafe(12),
}
PLACEHOLDERS = {"", "change_me"}


def step(msg: str) -> None:
    print(f"\n==> {msg}", flush=True)


def ensure_env() -> None:
    """Create .env if needed and fill in any empty secret, keeping existing values."""
    if not ENV.exists():
        ENV.write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
        print("Created .env from .env.example")
    text = ENV.read_text(encoding="utf-8")
    for key, make in SECRETS.items():
        match = re.search(rf"^{key}=(.*)$", text, flags=re.MULTILINE)
        if match is None:
            text = text.rstrip("\n") + f"\n{key}={make()}\n"
            print(f"Generated {key}")
        elif match.group(1).strip() in PLACEHOLDERS:
            text = text[: match.start(1)] + make() + text[match.end(1):]
            print(f"Generated {key}")
    ENV.write_text(text, encoding="utf-8")


def reload_env() -> None:
    from dotenv import load_dotenv

    load_dotenv(ENV, override=True)


def start_database() -> None:
    try:
        subprocess.run(["docker", "compose", "up", "-d", "--wait"], check=True)
    except FileNotFoundError:
        sys.exit("Docker isn't installed or isn't on PATH. Install Docker Desktop, start it, and rerun.")
    except subprocess.CalledProcessError:
        sys.exit("docker compose failed. Is Docker Desktop running? See the error above.")


def wait_for_migrations(timeout: float = 120) -> None:
    """Healthy means Postgres is up; also make sure the last migration ran."""
    import psycopg

    from app.db import get_admin_connection

    deadline = time.time() + timeout
    while True:
        try:
            with get_admin_connection() as conn:
                if conn.execute("SELECT to_regclass('public.audit_logs')").fetchone()[0]:
                    return
        except psycopg.OperationalError:
            pass
        if time.time() > deadline:
            sys.exit(
                "The database is up but the migrations in db/ didn't run. This happens when the\n"
                "Docker volume already held a database from before. Either apply db/*.sql by hand,\n"
                "or start fresh with: docker compose down -v   (this DELETES the database)."
            )
        time.sleep(2)


def main() -> None:
    step("Settings (.env)")
    ensure_env()
    reload_env()

    step("Starting Postgres (first start also applies db/*.sql)")
    start_database()
    wait_for_migrations()
    print("Database is up and migrated.")

    # Imported here, after .env is complete: these modules read it on import.
    from scripts import check_connection, embed_documents, generate_dataset, load_dataset, seed_auth, setup_app_role

    step("Restricted application login (rag_app)")
    setup_app_role.main()

    step("Demo users and Admins")
    seed_auth.main()

    step("Embedding the seed documents")
    embed_documents.main()

    if DATASET.exists():
        step(f"Synthetic dataset: using existing {DATASET}")
    else:
        step("Generating the synthetic dataset")
        generate_dataset.main()

    step("Loading, chunking and embedding the dataset (takes a minute the first time)")
    load_dataset.main()

    step("Connection check")
    check_connection.main()

    print(
        "\nDone. Next:\n"
        "  uvicorn app.api:app --reload        API + docs at http://127.0.0.1:8000/docs\n"
        "  pytest                              33 security and API tests\n"
        "  python -m scripts.eval_retrieval    retrieval quality + leak check"
    )


if __name__ == "__main__":
    main()
