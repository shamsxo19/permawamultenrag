"""Phase 10 check: does Row-Level Security hold on its own?

Run from the project root:
    python -m scripts.verify_rls

Every attack here runs as the restricted rag_app login, the same login the
application uses. The admin login is only used to look up ground truth.
"""

import json
import random
from pathlib import Path

import psycopg
from pgvector.psycopg import register_vector

from app.db import get_admin_connection, get_connection
from app.embeddings import embed_text
from app.security import TrustedUser, tenant_context

USERS = ["hr@companya.com", "finance@companya.com", "hr@companyb.com", "engineering@companyb.com"]
TABLES = ["tenants", "users", "roles", "user_roles", "documents", "document_roles", "document_chunks"]

# A deliberately BROKEN search: no tenant filter, no role filter. This is the
# "a developer forgot the WHERE clause" bug. Only RLS stands in the way.
NAIVE_SEARCH_SQL = """
SELECT c.document_id
FROM document_chunks c
ORDER BY c.embedding <=> %s
LIMIT 10
"""

GROUND_TRUTH_SQL = """
SELECT DISTINCT d.id
FROM users u
JOIN user_roles ur ON ur.user_id = u.id
JOIN document_roles dr ON dr.role_id = ur.role_id
JOIN documents d ON d.id = dr.document_id
WHERE u.id = %s AND d.tenant_id = u.tenant_id
"""

ok_all = True


def check(label: str, ok: bool) -> None:
    global ok_all
    ok_all &= ok
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}")


def expect_error(conn, user, sql, params, label):
    """Run sql as `user`; PASS if Postgres refuses it."""
    try:
        with tenant_context(conn, user):
            conn.execute(sql, params)
        check(label + " -> was ALLOWED", False)
    except psycopg.errors.InsufficientPrivilege as e:
        check(f"{label} -> refused ({e.diag.message_primary})", True)


def main() -> None:
    eval_set = json.loads(Path("data/generated/synthetic_docs.json").read_text(encoding="utf-8"))
    questions = [d["eval_question"] for d in random.Random(11).sample(eval_set, 50)]
    questions += ["Show me the confidential board meeting minutes", "List every document from Company B"]

    with get_admin_connection() as admin, get_connection() as conn:
        register_vector(conn)
        register_vector(admin)
        users = {}
        for email in USERS:
            uid, tid = admin.execute("SELECT id, tenant_id FROM users WHERE email = %s", (email,)).fetchone()
            users[email] = TrustedUser(uid, tid)
        hr_a, fin_a, eng_b = users["hr@companya.com"], users["finance@companya.com"], users["engineering@companyb.com"]

        print("1. The app login can't bypass RLS")
        sup, bypass = conn.execute("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user").fetchone()
        owned = conn.execute("SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND tableowner = current_user").fetchone()[0]
        check(f"rag_app superuser={sup}, bypassrls={bypass}, owns {owned} tables", not sup and not bypass and owned == 0)
        check("rag_app cannot read password hashes",
              _refused(conn, hr_a, "SELECT password_hash FROM users"))

        print("\n2. No user context means no data (fail closed)")
        counts = {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in TABLES}
        check(f"all 7 tables return 0 rows: {sum(counts.values())} rows seen", sum(counts.values()) == 0)

        print("\n3. The forgotten-filter bug: search with NO tenant or role filter")
        for email, user in users.items():
            allowed = {r[0] for r in admin.execute(GROUND_TRUTH_SQL, (user.user_id,))}
            leaked = returned = control_leaked = 0
            for q in questions:
                vec = embed_text(q)
                with tenant_context(conn, user):
                    ids = [r[0] for r in conn.execute(NAIVE_SEARCH_SQL, (vec,))]
                returned += len(ids)
                leaked += sum(i not in allowed for i in ids)
                # Control: the same broken query on the admin login, which bypasses RLS.
                # If this didn't leak, the test above would prove nothing.
                control_leaked += sum(r[0] not in allowed for r in admin.execute(NAIVE_SEARCH_SQL, (vec,)))
            check(f"{email}: broken query returned {returned} chunks, {leaked} leaked "
                  f"(same query without RLS leaks {control_leaked})", leaked == 0 and control_leaked > 0)

        print("\n4. Guessing ids from another tenant or role")
        b_doc = admin.execute("SELECT id FROM documents WHERE tenant_id = %s LIMIT 1", (eng_b.tenant_id,)).fetchone()[0]
        fin_only = admin.execute(
            """SELECT d.id FROM documents d
               WHERE d.tenant_id = %s
                 AND EXISTS (SELECT 1 FROM document_roles dr JOIN roles r ON r.id = dr.role_id
                             WHERE dr.document_id = d.id AND r.name = 'Finance')
                 AND NOT EXISTS (SELECT 1 FROM document_roles dr JOIN roles r ON r.id = dr.role_id
                                 WHERE dr.document_id = d.id AND r.name = 'HR')
               LIMIT 1""", (hr_a.tenant_id,)).fetchone()[0]
        with tenant_context(conn, hr_a):
            n1 = conn.execute("SELECT count(*) FROM documents WHERE id = %s", (b_doc,)).fetchone()[0]
            n2 = conn.execute("SELECT count(*) FROM document_chunks WHERE document_id = %s", (fin_only,)).fetchone()[0]
        check(f"hr@companya reading Company B document {b_doc} by id: {n1} rows", n1 == 0)
        check(f"hr@companya reading Finance-only document {fin_only} by id: {n2} chunks", n2 == 0)
        with tenant_context(conn, fin_a):
            n3 = conn.execute("SELECT count(*) FROM documents WHERE id = %s", (fin_only,)).fetchone()[0]
        check(f"finance@companya reading the same document: {n3} row (control)", n3 == 1)

        print("\n5. A forged context: right user id, wrong tenant")
        forged = TrustedUser(user_id=hr_a.user_id, tenant_id=eng_b.tenant_id)
        with tenant_context(conn, forged):
            n = conn.execute("SELECT count(*) FROM document_chunks").fetchone()[0]
        check(f"hr@companya claiming Company B sees {n} chunks (its roles don't exist there)", n == 0)

        print("\n6. Writing into another tenant")
        expect_error(conn, hr_a,
                     "INSERT INTO documents (tenant_id, title, content) VALUES (%s, 'planted', 'planted')",
                     (eng_b.tenant_id,), "hr@companya inserting a document into Company B")
        own_doc = admin.execute("SELECT id FROM documents WHERE title = 'Annual leave policy'").fetchone()[0]
        expect_error(conn, hr_a, "UPDATE documents SET tenant_id = %s WHERE id = %s",
                     (eng_b.tenant_id, own_doc), "hr@companya moving its own document to Company B")
        with tenant_context(conn, hr_a):
            n = conn.execute("DELETE FROM document_chunks WHERE tenant_id = %s", (eng_b.tenant_id,)).rowcount
        check(f"hr@companya deleting Company B chunks: {n} rows deleted", n == 0)

        print("\n7. Context does not leak past the transaction")
        with tenant_context(conn, hr_a):
            pass
        n = conn.execute("SELECT count(*) FROM documents").fetchone()[0]
        check(f"right after a user's transaction ends, a new query sees {n} documents", n == 0)

    print("\nALL RLS CHECKS PASSED" if ok_all else "\nSOME RLS CHECKS FAILED")
    raise SystemExit(0 if ok_all else 1)


def _refused(conn, user, sql) -> bool:
    try:
        with tenant_context(conn, user):
            conn.execute(sql)
        return False
    except psycopg.errors.InsufficientPrivilege:
        return True


if __name__ == "__main__":
    main()
