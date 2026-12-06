"""Permission-aware vector retrieval over document chunks.

The security rule: authorization happens INSIDE the database query, before
ranking. We never fetch the globally closest chunks and filter afterwards.

The caller passes a TrustedUser (later: built from a verified login token).
Roles are looked up from the database, never accepted from the client.

Two walls, on purpose (defense in depth):
  1. This query filters by tenant and role itself.
  2. It runs as rag_app inside tenant_context(), so Postgres Row-Level
     Security applies the same rules again. If this query ever lost its
     filters, RLS would still hide other tenants and unauthorized documents.
"""

from dataclasses import dataclass

import psycopg
from pgvector.psycopg import register_vector

from app.embeddings import embed_text
from app.security import TrustedUser, tenant_context

# Read this query top to bottom:
#  1. `me` finds the user's tenant from the users table (trusted source).
#  2. Candidates are chunks in that tenant whose version is the document's
#     current version (old versions are history, never searched).
#  3. EXISTS keeps a chunk only if at least one of the user's roles is allowed
#     on the parent document. Chunks inherit their document's permissions, so
#     revoking a role hides every chunk at once. EXISTS answers yes/no, so two
#     matching roles never duplicate a chunk (a JOIN would).
#  4. Only surviving chunks are ranked by cosine distance (<=>); top k returned.
AUTHORIZED_SEARCH_SQL = """
WITH me AS (
    SELECT id, tenant_id
    FROM users
    WHERE id = %(user_id)s
)
SELECT
    c.id,
    c.document_id,
    d.title,
    c.chunk_index,
    c.content,
    c.embedding <=> %(query_embedding)s AS distance
FROM document_chunks c
JOIN documents d
  ON d.id = c.document_id
 AND d.tenant_id = c.tenant_id
 AND c.version = d.current_version
JOIN me ON c.tenant_id = me.tenant_id
WHERE c.embedding IS NOT NULL
  AND EXISTS (
        SELECT 1
        FROM document_roles dr
        JOIN user_roles ur
          ON ur.role_id = dr.role_id
         AND ur.tenant_id = dr.tenant_id
        WHERE dr.document_id = d.id
          AND dr.tenant_id = d.tenant_id
          AND ur.user_id = me.id
  )
ORDER BY distance
LIMIT %(k)s
"""


@dataclass
class RetrievedChunk:
    chunk_id: int
    document_id: int
    title: str
    chunk_index: int
    content: str
    distance: float

    @property
    def similarity(self) -> float:
        """Cosine similarity = 1 - cosine distance (higher is more similar)."""
        return 1.0 - self.distance


def search_authorized(
    conn: psycopg.Connection,
    user: TrustedUser,
    query: str,
    k: int = 5,
    min_similarity: float | None = None,
) -> list[RetrievedChunk]:
    """Return the top-k chunks this user may see, most similar first.

    min_similarity drops weak matches, so a question with no good answer in
    the user's documents gets [] instead of irrelevant text.
    An unknown user, or one with no authorized documents, gets [].
    """
    if k < 1:
        raise ValueError("k must be at least 1")
    register_vector(conn)
    query_embedding = embed_text(query)  # embed before opening the transaction
    with tenant_context(conn, user):
        rows = conn.execute(
            AUTHORIZED_SEARCH_SQL,
            {"user_id": user.user_id, "query_embedding": query_embedding, "k": k},
        ).fetchall()
    results = [RetrievedChunk(*row[:5], distance=float(row[5])) for row in rows]
    if min_similarity is not None:
        results = [r for r in results if r.similarity >= min_similarity]
    return results
