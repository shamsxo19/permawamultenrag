"""The generation step and the audit trail.

A spy model stands in for Claude, so these tests are free, offline and
deterministic, and they can inspect exactly what WOULD have been sent to the LLM.
"""

import uuid

import psycopg
import pytest

from app.api import app, get_answer_model
from app.db import get_connection
from app.llm import Citation, LLMAnswer
from app.rag import NOT_FOUND
from app.security import TrustedUser, tenant_context
from tests.conftest import ACCOUNTS, auth
from tests.test_api_access import QUESTIONS


class SpyModel:
    model = "spy"

    def __init__(self):
        self.calls = []
        self.bad_citation = False

    def answer(self, question, sources):
        self.calls.append((question, sources))
        cites = [Citation(0, sources[0].content[:40])]
        if self.bad_citation:
            cites.append(Citation(99, "made-up source"))  # index we never sent
        return LLMAnswer(text="spy answer", citations=cites, model=self.model, stop_reason="end_turn")


@pytest.fixture
def spy():
    s = SpyModel()
    app.dependency_overrides[get_answer_model] = lambda: s
    yield s
    app.dependency_overrides.pop(get_answer_model, None)


@pytest.mark.parametrize("account", list(ACCOUNTS))
def test_llm_never_receives_unauthorized_chunks(client, tokens, allowed_docs, spy, account):
    for q in QUESTIONS:
        assert client.post("/ask", headers=auth(tokens[account]), json={"question": q}).status_code == 200
    sent = {s.document_id for _, sources in spy.calls for s in sources}
    assert sent, "expected the model to be called at least once"
    assert sent <= allowed_docs[account], f"{account}: LLM was sent {sent - allowed_docs[account]}"


def test_citations_only_point_at_sent_chunks(client, tokens, spy):
    spy.bad_citation = True
    r = client.post("/ask", headers=auth(tokens["hr_a"]), json={"question": "How many days of annual leave?"}).json()
    assert r["citations"], "the valid citation should survive"
    assert all(c["chunk_id"] in r["retrieved_chunk_ids"] for c in r["citations"])


def test_off_topic_question_never_reaches_the_llm(client, tokens, spy):
    r = client.post("/ask", headers=auth(tokens["hr_a"]), json={"question": "What is the boiling point of mercury?"})
    assert r.json()["answer"] == NOT_FOUND
    assert spy.calls == []


def test_ask_is_audited_without_storing_the_question(client, tokens, admin_db, spy):
    question = f"Unique audit probe {uuid.uuid4()} about annual leave"
    client.post("/ask", headers=auth(tokens["hr_a"]), json={"question": question})
    row = admin_db.execute(
        "SELECT action, outcome, query_length, document_ids, metadata::text FROM audit_logs "
        "WHERE action = 'ask' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    admin_db.commit()
    assert row[0] == "ask" and row[2] == len(question) and row[3]
    assert question not in row[4]  # metadata holds ids and model name, not the text
    leaked = admin_db.execute("SELECT count(*) FROM audit_logs WHERE metadata::text LIKE %s",
                              (f"%{question}%",)).fetchone()[0]
    admin_db.commit()
    assert leaked == 0


def test_failed_login_is_audited(client, admin_db):
    before = admin_db.execute("SELECT count(*) FROM audit_logs WHERE action='login' AND outcome='failed'").fetchone()[0]
    admin_db.commit()
    client.post("/auth/login", json={"tenant": "company-a", "email": "hr@companya.com", "password": "nope"})
    after = admin_db.execute("SELECT count(*) FROM audit_logs WHERE action='login' AND outcome='failed'").fetchone()[0]
    admin_db.commit()
    assert after == before + 1


def test_denied_document_view_is_audited(client, tokens, allowed_docs, admin_db):
    other = next(iter(allowed_docs["eng_b"]))
    client.get(f"/documents/{other}", headers=auth(tokens["hr_a"]))
    row = admin_db.execute(
        "SELECT outcome, metadata->>'requested_id' FROM audit_logs WHERE action='document_view' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    admin_db.commit()
    assert row == ("not_found", str(other))


def test_only_admins_read_the_audit_log_and_only_their_tenant(client, tokens, admin_db):
    assert client.get("/audit", headers=auth(tokens["hr_a"])).status_code == 403
    entries = client.get("/audit?limit=500", headers=auth(tokens["admin_a"])).json()
    assert entries
    a_users = {r[0] for r in admin_db.execute("SELECT id FROM users WHERE tenant_id = 1")}
    admin_db.commit()
    assert {e["user_id"] for e in entries if e["user_id"] is not None} <= a_users


def test_app_login_cannot_alter_or_delete_audit_rows(admin_db):
    uid, tid = admin_db.execute("SELECT id, tenant_id FROM users WHERE email='admin@companya.com'").fetchone()
    admin_db.commit()
    with get_connection() as conn:
        for sql in ("UPDATE audit_logs SET outcome = 'allowed'", "DELETE FROM audit_logs"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with tenant_context(conn, TrustedUser(uid, tid)):
                    conn.execute(sql)


def test_cannot_write_audit_rows_for_someone_else(admin_db):
    uid, tid = admin_db.execute("SELECT id, tenant_id FROM users WHERE email='hr@companya.com'").fetchone()
    admin_db.commit()
    with get_connection() as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with tenant_context(conn, TrustedUser(uid, tid)):
                conn.execute(
                    "INSERT INTO audit_logs (request_id, tenant_id, user_id, action, outcome) VALUES (%s, %s, %s, 'search', 'allowed')",
                    (uuid.uuid4(), tid, uid + 1),
                )
