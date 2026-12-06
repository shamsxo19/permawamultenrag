"""Adding and updating documents.

These are admin-side operations. The tenant and roles here come from the
admin's own trusted context (later: their login), never from document text.

They work on either connection: as rag_app inside tenant_context(), RLS's
WITH CHECK rejects any row for a tenant other than the admin's own.
"""

import psycopg
from pgvector.psycopg import register_vector

from app.chunking import chunk_text
from app.embeddings import embed_texts


def _write_chunks(conn: psycopg.Connection, document_id: int, tenant_id: int, version: int, content: str) -> int:
    chunks = chunk_text(content)
    vectors = embed_texts(chunks)
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO document_chunks (document_id, tenant_id, version, chunk_index, content, embedding)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            [(document_id, tenant_id, version, i, chunk, vec) for i, (chunk, vec) in enumerate(zip(chunks, vectors))],
        )
    return len(chunks)


def add_document(
    conn: psycopg.Connection,
    tenant_id: int,
    title: str,
    content: str,
    role_names: list[str],
    source: str = "upload",
) -> int:
    """Create a document, its permissions and its chunks in one transaction.

    role_names are looked up inside the same tenant only. A role name that
    doesn't exist in this tenant is an error, never silently skipped, so a
    typo can't create a document nobody (or the wrong people) can see.
    """
    register_vector(conn)
    with conn.transaction():
        # Take the id from the sequence first instead of INSERT ... RETURNING.
        # Under RLS, RETURNING must pass the SELECT policies, and a brand-new
        # document has no roles yet, so nobody is allowed to read it back.
        doc_id = conn.execute("SELECT nextval('documents_id_seq')").fetchone()[0]
        conn.execute(
            """
            INSERT INTO documents (id, tenant_id, title, content, current_version, source)
            VALUES (%s, %s, %s, %s, 1, %s)
            """,
            (doc_id, tenant_id, title, content, source),
        )

        role_rows = conn.execute(
            "SELECT id, name FROM roles WHERE tenant_id = %s AND name = ANY(%s)",
            (tenant_id, role_names),
        ).fetchall()
        missing = set(role_names) - {name for _, name in role_rows}
        if missing:
            raise ValueError(f"Unknown roles for tenant {tenant_id}: {sorted(missing)}")

        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO document_roles (document_id, role_id, tenant_id) VALUES (%s, %s, %s)",
                [(doc_id, role_id, tenant_id) for role_id, _ in role_rows],
            )

        _write_chunks(conn, doc_id, tenant_id, 1, content)
    return doc_id


def update_document(conn: psycopg.Connection, document_id: int, new_content: str) -> int:
    """Store new content as the next version. Returns the new version number.

    New chunks are written first, then current_version is bumped, all in one
    transaction. Searches see either the old version or the new one, never a
    mix, and never both. Old chunks stay in the table as history.
    """
    register_vector(conn)
    with conn.transaction():
        row = conn.execute(
            "SELECT tenant_id, current_version FROM documents WHERE id = %s FOR UPDATE",
            (document_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Document {document_id} not found")
        tenant_id, version = row
        new_version = version + 1
        _write_chunks(conn, document_id, tenant_id, new_version, new_content)
        conn.execute(
            """
            UPDATE documents
            SET content = %s, current_version = %s, updated_at = CURRENT_TIMESTAMP
            WHERE id = %s
            """,
            (new_content, new_version, document_id),
        )
    return new_version


def chunk_missing_documents(conn: psycopg.Connection) -> int:
    """Create chunks for any document whose current version has none yet
    (for example the three original seed documents). Returns how many."""
    register_vector(conn)
    rows = conn.execute(
        """
        SELECT d.id, d.tenant_id, d.current_version, d.content
        FROM documents d
        WHERE NOT EXISTS (
            SELECT 1 FROM document_chunks c
            WHERE c.document_id = d.id AND c.version = d.current_version
        )
        ORDER BY d.id
        """
    ).fetchall()
    with conn.transaction():
        for doc_id, tenant_id, version, content in rows:
            _write_chunks(conn, doc_id, tenant_id, version, content)
    return len(rows)
