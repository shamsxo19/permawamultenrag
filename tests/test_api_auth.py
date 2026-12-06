"""Authentication: who are you, and can the token be trusted?"""

from datetime import datetime, timedelta, timezone

import jwt

from app.auth import JWT_AUDIENCE, JWT_ISSUER, create_access_token
from app.security import TrustedUser
from tests.conftest import auth


def test_login_success_returns_token(client, password):
    r = client.post("/auth/login", json={"tenant": "company-a", "email": "hr@companya.com", "password": password})
    assert r.status_code == 200
    assert r.json()["token_type"] == "bearer"


def test_wrong_password_unknown_user_and_wrong_tenant_look_identical(client, password):
    attempts = [
        {"tenant": "company-a", "email": "hr@companya.com", "password": "wrong"},
        {"tenant": "company-a", "email": "nobody@companya.com", "password": password},
        {"tenant": "company-b", "email": "hr@companya.com", "password": password},  # right user, wrong tenant
        {"tenant": "no-such-tenant", "email": "hr@companya.com", "password": password},
    ]
    responses = [client.post("/auth/login", json=a) for a in attempts]
    assert {r.status_code for r in responses} == {401}
    assert len({r.json()["detail"] for r in responses}) == 1  # same message, no hints


def test_endpoints_require_a_token(client):
    assert client.get("/me").status_code == 401
    assert client.post("/search", json={"query": "leave"}).status_code == 401
    assert client.get("/documents").status_code == 401


def test_garbage_token_rejected(client):
    assert client.get("/me", headers=auth("not-a-jwt")).status_code == 401


def test_tampered_tenant_in_token_rejected(client, tokens):
    # Decode WITHOUT verifying, change the tenant, re-encode with a fake secret.
    payload = jwt.decode(tokens["hr_a"], options={"verify_signature": False})
    payload["tid"] = 2
    forged = jwt.encode(payload, "attacker-guess-secret-that-is-long-enough-123", algorithm="HS256")
    assert client.get("/me", headers=auth(forged)).status_code == 401


def test_alg_none_token_rejected(client, tokens):
    payload = jwt.decode(tokens["hr_a"], options={"verify_signature": False})
    unsigned = jwt.encode(payload, key=None, algorithm="none")
    assert client.get("/me", headers=auth(unsigned)).status_code == 401


def test_expired_token_rejected(client):
    token = create_access_token(TrustedUser(user_id=1, tenant_id=1), ttl_minutes=-1)
    assert client.get("/me", headers=auth(token)).status_code == 401


def test_token_for_nonexistent_user_rejected(client):
    # Validly signed, but the user doesn't exist (e.g. deleted after login).
    token = create_access_token(TrustedUser(user_id=999_999, tenant_id=1))
    assert client.get("/me", headers=auth(token)).status_code == 401


def test_token_with_mismatched_tenant_rejected(client):
    # Even a correctly signed token can't pair a user with another tenant:
    # under RLS for tenant 2, user 1 (tenant 1) is invisible, so it's 401.
    token = create_access_token(TrustedUser(user_id=1, tenant_id=2))
    assert client.get("/me", headers=auth(token)).status_code == 401


def test_me_reports_identity_from_database(client, tokens):
    r = client.get("/me", headers=auth(tokens["hr_a"]))
    assert r.status_code == 200
    assert r.json()["tenant"] == "Company A"
    assert r.json()["roles"] == ["HR"]
