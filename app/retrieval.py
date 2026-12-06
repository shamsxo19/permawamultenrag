"""Permission-aware vector retrieval.

The security rule: authorization happens INSIDE the database query, before
ranking. We never fetch the globally closest documents and filter afterwards.

The caller passes a trusted user_id (later: taken from a verified login token).
The tenant and roles are looked up from the database, never accepted from the
client.
"""

from dataclasses import dataclass

import psycopg
from pgvector.psycopg import register_vector

from app.embeddings import embed_text

# Read this query top to bottom:
#  1. `me` finds the user's tenant from the users table (trusted source).
#  2. Only documents in that tenant are candidates.
#  3. EXISTS keeps a document only if at least one of the user's roles is
#     allowed on it. EXISTS answers yes/no, so a user with two roles that both
#     allow a document still gets that document once (a JOIN would duplicate it).
#  4. Only the surviving documents are ranked by cosine distance (<=>),
#     and the top k are returned.
AUTHORIZED_SEARCH_SQL = """
WITH me AS (
    SELECT id, tenant_id
    FROM users
    WHERE id = %(user_id)s
)
SELECT
    d.id,
    d.content,
    d.embedding <=> %(query_embedding)s AS distance
FROM documents d
JOIN me ON d.tenant_id = me.tenant_id
WHERE d.embedding IS NOT NULL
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
class RetrievedDocument:
    id: int
    content: str
    distance: float

    @property
    def similarity(self) -> float:
        """Cosine similarity = 1 - cosine distance (higher is more similar)."""
        return 1.0 - self.distance


def search_authorized(
    conn: psycopg.Connection, user_id: int, query: str, k: int = 5
) -> list[RetrievedDocument]:
    """Return the top-k documents this user is allowed to see, most similar first.

    An unknown user_id, or a user with no authorized documents, gets [].
    """
    if k < 1:
        raise ValueError("k must be at least 1")
    register_vector(conn)
    query_embedding = embed_text(query)
    rows = conn.execute(
        AUTHORIZED_SEARCH_SQL,
        {"user_id": user_id, "query_embedding": query_embedding, "k": k},
    ).fetchall()
    return [RetrievedDocument(id=r[0], content=r[1], distance=float(r[2])) for r in rows]
