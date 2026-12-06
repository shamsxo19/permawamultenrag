"""Audit logging. Records ids and hashes, never document text or raw questions."""

import hashlib
import json
import uuid

import psycopg
from psycopg.types.json import Jsonb


def new_request_id() -> uuid.UUID:
    return uuid.uuid4()


def query_fingerprint(text: str | None) -> tuple[str | None, int | None]:
    if text is None:
        return None, None
    return hashlib.sha256(text.encode("utf-8")).hexdigest(), len(text)


def record(
    conn: psycopg.Connection,
    *,
    request_id: uuid.UUID,
    tenant_id: int,
    user_id: int,
    action: str,
    outcome: str,
    query: str | None = None,
    document_ids: list[int] | None = None,
    chunk_ids: list[int] | None = None,
    metadata: dict | None = None,
) -> None:
    """Write one audit row. Must be called inside tenant_context(): the RLS
    policy only accepts rows for the current tenant and user."""
    sha, length = query_fingerprint(query)
    conn.execute(
        """
        INSERT INTO audit_logs (request_id, tenant_id, user_id, action, outcome,
                                query_sha256, query_length, document_ids, chunk_ids, metadata)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (request_id, tenant_id, user_id, action, outcome, sha, length,
         sorted(set(document_ids or [])), list(chunk_ids or []), Jsonb(metadata or {})),
    )


def record_login(conn: psycopg.Connection, request_id: uuid.UUID, tenant_slug: str, user_id: int | None, success: bool) -> None:
    conn.execute("SELECT audit_record_login(%s, %s, %s, %s)", (request_id, tenant_slug, user_id, success))
