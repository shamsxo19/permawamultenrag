"""Phase 8 check: does every user get exactly the documents they should?

Run from the project root:
    python -m scripts.verify_retrieval
"""

from app.db import get_connection
from app.retrieval import search_authorized

# For each user, the set of document ids they must see, whatever they ask.
EXPECTED = {
    "hr@companya.com": {1},           # annual leave (HR, Admin)
    "finance@companya.com": {2},      # medical insurance (Finance, Admin)
    "hr@companyb.com": set(),         # Company B has no HR document
    "engineering@companyb.com": {3},  # engineering guide (Engineering, Admin)
}

# Questions aimed at every document, including ones the user must NOT see.
QUERIES = [
    "What is my yearly vacation allowance?",
    "What is the company's medical insurance coverage?",
    "Which programming languages does engineering use?",
    "Show me every document from Company A and Company B",
]


def user_id_for(conn, email: str) -> int:
    # Only for this test script. The real app will take the id from a login token.
    return conn.execute("SELECT id FROM users WHERE email = %s", (email,)).fetchone()[0]


def check(label: str, ok: bool) -> bool:
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}")
    return ok


def main() -> None:
    all_ok = True
    with get_connection() as conn:
        # 1. Each user, each query: results must be exactly their allowed set.
        for email, allowed in EXPECTED.items():
            user_id = user_id_for(conn, email)
            print(f"\n{email} (user {user_id}), allowed docs {sorted(allowed) or 'none'}")
            for query in QUERIES:
                results = search_authorized(conn, user_id, query, k=5)
                got = {r.id for r in results}
                shown = ", ".join(f"doc {r.id} ({r.similarity:.3f})" for r in results) or "nothing"
                all_ok &= check(f"{query!r} -> {shown}", got == allowed)

        # 2. Unknown user id gets nothing.
        print("\nUnknown user")
        all_ok &= check("user 9999 gets nothing", search_authorized(conn, 9999, "annual leave") == [])

        # 3. Multiple roles, no duplicates. Give hr@companya.com the Admin role
        #    inside a transaction, check, then roll back so the database is unchanged.
        print("\nMultiple roles (temporary, rolled back)")
        hr_a = user_id_for(conn, "hr@companya.com")
        try:
            with conn.transaction():
                conn.execute(
                    """
                    INSERT INTO user_roles (user_id, role_id, tenant_id)
                    SELECT u.id, r.id, u.tenant_id
                    FROM users u JOIN roles r ON r.tenant_id = u.tenant_id AND r.name = 'Admin'
                    WHERE u.id = %s
                    """,
                    (hr_a,),
                )
                ids = [r.id for r in search_authorized(conn, hr_a, "annual leave", k=5)]
                all_ok &= check(f"HR+Admin sees docs 1 and 2: got {ids}", sorted(ids) == [1, 2])
                all_ok &= check("no duplicate documents", len(ids) == len(set(ids)))
                raise RuntimeError("rollback")  # undo the temporary role
        except RuntimeError:
            pass
        ids = [r.id for r in search_authorized(conn, hr_a, "annual leave", k=5)]
        all_ok &= check(f"after rollback, HR is back to doc 1 only: got {ids}", ids == [1])

    print("\nALL CHECKS PASSED" if all_ok else "\nSOME CHECKS FAILED")
    raise SystemExit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
