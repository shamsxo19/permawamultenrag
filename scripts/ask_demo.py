"""Ask a question as a demo user and print the cited answer.

Run from the project root:
    python -m scripts.ask_demo hr@companya.com "How many days of annual leave does the Sales team get?"

Uses Claude when ANTHROPIC_API_KEY is set in .env, otherwise the offline
extractive stand-in (so you can see the pipeline work before adding a key).
"""

import sys

from app.db import get_admin_connection, get_connection
from app.llm import default_answer_model
from app.rag import answer_question
from app.security import TrustedUser


def main() -> None:
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    email, question = sys.argv[1], sys.argv[2]
    with get_admin_connection() as admin:  # demo shortcut; the API gets this from the login token
        row = admin.execute("SELECT id, tenant_id FROM users WHERE email = %s", (email,)).fetchone()
    if row is None:
        raise SystemExit(f"No user {email}")
    llm = default_answer_model()
    with get_connection() as conn:
        result = answer_question(conn, TrustedUser(*row), question, llm)
    print(f"Model: {result.model or '(not called)'}\n")
    print(result.answer, "\n")
    for i, c in enumerate(result.citations, 1):
        print(f"[{i}] doc {c.document_id} \"{c.title}\" (chunk {c.chunk_id}): {c.cited_text!r}")


if __name__ == "__main__":
    main()
