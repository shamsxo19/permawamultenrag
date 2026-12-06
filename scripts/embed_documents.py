"""Phase 7: fill in the embedding column for documents that don't have one yet.

Run from the project root:
    python -m scripts.embed_documents

Safe to run again: it only touches rows where embedding IS NULL.
"""

from pgvector.psycopg import register_vector

from app.db import get_admin_connection
from app.embeddings import embed_texts


def main() -> None:
    with get_admin_connection() as conn:
        # Teach psycopg how to send numpy arrays as pgvector 'vector' values.
        register_vector(conn)

        with conn.cursor() as cur:
            cur.execute("SELECT id, content FROM documents WHERE embedding IS NULL ORDER BY id")
            rows = cur.fetchall()

            if not rows:
                print("All documents already have embeddings. Nothing to do.")
            else:
                ids = [row[0] for row in rows]
                contents = [row[1] for row in rows]
                print(f"Embedding {len(rows)} documents...")
                vectors = embed_texts(contents)

                # One parameterized UPDATE per document, sent as a batch.
                cur.executemany(
                    "UPDATE documents SET embedding = %s WHERE id = %s",
                    list(zip(vectors, ids)),
                )
                print(f"Stored {cur.rowcount if cur.rowcount >= 0 else len(rows)} embeddings.")

            # Verify: every document should now have a 384-dimension vector.
            cur.execute(
                "SELECT id, vector_dims(embedding), round(vector_norm(embedding)::numeric, 4), left(content, 45) "
                "FROM documents ORDER BY id"
            )
            print("\n id | dims | length | content")
            for doc_id, dims, norm, content in cur.fetchall():
                print(f" {doc_id:>2} | {dims} | {norm} | {content}")
    # Leaving the `with get_connection()` block commits the transaction.


if __name__ == "__main__":
    main()
