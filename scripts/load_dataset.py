"""Phase 9: chunk the existing documents and load the synthetic dataset.

Run from the project root (after python -m scripts.generate_dataset):
    python -m scripts.load_dataset

Safe to rerun: existing documents are only chunked if they have no chunks,
and the synthetic set is skipped if it's already loaded.
"""

import json
import time
from pathlib import Path

from app.db import get_admin_connection
from app.ingest import add_document, chunk_missing_documents

DATASET = Path("data/generated/synthetic_docs.json")


def main() -> None:
    with get_admin_connection() as conn:
        n = chunk_missing_documents(conn)
        print(f"Chunked {n} existing document(s) that had no chunks.")

        already = conn.execute("SELECT count(*) FROM documents WHERE source = 'synthetic'").fetchone()[0]
        if already:
            print(f"Synthetic dataset already loaded ({already} documents). Skipping.")
        else:
            docs = json.loads(DATASET.read_text(encoding="utf-8"))
            tenant_ids = dict(conn.execute("SELECT name, id FROM tenants").fetchall())
            start = time.time()
            for i, doc in enumerate(docs, 1):
                add_document(
                    conn,
                    tenant_id=tenant_ids[doc["tenant"]],
                    title=doc["title"],
                    content=doc["content"],
                    role_names=doc["roles"],
                    source="synthetic",
                )
                if i % 100 == 0:
                    print(f"  loaded {i}/{len(docs)} ({time.time() - start:.0f}s)")
            print(f"Loaded {len(docs)} synthetic documents in {time.time() - start:.0f}s.")

        print("\nTenant      | documents | live chunks")
        for name, docs_n, chunks_n in conn.execute(
            """
            SELECT t.name,
                   (SELECT count(*) FROM documents d WHERE d.tenant_id = t.id),
                   (SELECT count(*) FROM document_chunks c
                      JOIN documents d ON d.id = c.document_id AND c.version = d.current_version
                     WHERE c.tenant_id = t.id)
            FROM tenants t ORDER BY t.id
            """
        ):
            print(f"{name:<11} | {docs_n:>9} | {chunks_n:>11}")


if __name__ == "__main__":
    main()
