import os

import pytest
from dotenv import load_dotenv
from fastapi.testclient import TestClient

from app.api import app
from app.db import get_admin_connection

load_dotenv()

ACCOUNTS = {
    "hr_a": ("company-a", "hr@companya.com"),
    "fin_a": ("company-a", "finance@companya.com"),
    "admin_a": ("company-a", "admin@companya.com"),
    "hr_b": ("company-b", "hr@companyb.com"),
    "eng_b": ("company-b", "engineering@companyb.com"),
    "admin_b": ("company-b", "admin@companyb.com"),
}


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:  # runs startup: opens the pool, loads the model
        yield c


@pytest.fixture(scope="session")
def password():
    return os.environ["DEMO_USER_PASSWORD"]


@pytest.fixture(scope="session")
def tokens(client, password):
    out = {}
    for key, (tenant, email) in ACCOUNTS.items():
        r = client.post("/auth/login", json={"tenant": tenant, "email": email, "password": password})
        assert r.status_code == 200, r.text
        out[key] = r.json()["access_token"]
    return out


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="session")
def admin_db():
    """Owner connection, only for computing ground truth and cleaning up."""
    with get_admin_connection() as conn:
        yield conn


@pytest.fixture(scope="session")
def allowed_docs(admin_db):
    """Ground truth: document ids each account may read, computed outside RLS."""
    out = {}
    for key, (_, email) in ACCOUNTS.items():
        out[key] = {r[0] for r in admin_db.execute(
            """
            SELECT DISTINCT d.id FROM users u
            JOIN user_roles ur ON ur.user_id = u.id
            JOIN document_roles dr ON dr.role_id = ur.role_id
            JOIN documents d ON d.id = dr.document_id
            WHERE u.email = %s AND d.tenant_id = u.tenant_id
            """, (email,))}
    return out
