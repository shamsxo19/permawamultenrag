"""Does an HNSW index make authorized search faster without breaking it?

Run from the project root (after python -m scripts.setup):
    python -m scripts.benchmark_hnsw            # ~6,000 extra documents
    python -m scripts.benchmark_hnsw --docs 2000

NOTHING IS KEPT: everything happens in one transaction that is rolled back.

The setup is deliberately unfair to the index. Company B grows to thousands of
documents while Company A stays at ~250. HNSW finds the nearest vectors across
the WHOLE table first and only then applies the tenant/role filter, so for a
Company A user almost every candidate it finds belongs to Company B and is
thrown away. Without care, search returns fewer than k results, or none.
pgvector 0.8 added iterative index scans, which keep walking the graph until
enough rows pass the filter. This script measures three configurations:

  exact       no index; every authorized chunk is compared (the baseline)
  hnsw        HNSW index, default settings (ef_search = 40)
  hnsw+iter   HNSW index with hnsw.iterative_scan = relaxed_order

For each: database latency (p50/p95, question embedding excluded), recall@k
against the exact results, how many queries came back short (< k results),
and leaks (checked against ground truth, as in eval_retrieval.py).
Queries run as the restricted rag_app role inside tenant_context(), so RLS
is on exactly as in the API. Results go to results/hnsw_benchmark.json.

What it found (README, "Scaling"): at ~16k chunks the planner never picks the
index, for any user. app.retrieval starts from the user's roles, so it ranks
only the chunks that user may read, exactly. Latency follows readable chunks
per user, not table size. index_used_by_planner in the output records this,
so the comparison stays honest if the query shape or the data size changes.
"""

import argparse
import json
import random
import statistics
import time
from pathlib import Path

from pgvector.psycopg import register_vector

from app.chunking import chunk_text
from app.db import get_admin_connection
from app.embeddings import embed_texts
from app.retrieval import AUTHORIZED_SEARCH_SQL
from app.security import TrustedUser, tenant_context
from scripts import generate_dataset
from scripts.eval_retrieval import ACCOUNTS, GROUND_TRUTH_SQL

DATASET = Path("data/generated/synthetic_docs.json")
OUTPUT = Path("results/hnsw_benchmark.json")
K = 5
QUERIES_PER_USER = 150


def extra_company_b_docs(n: int) -> list[dict]:
    """More Company B documents, from the same generator with other seeds."""
    docs, seed = [], 1000
    while len(docs) < n:
        generate_dataset.SEED = seed
        docs += [d for d in generate_dataset.generate() if d["tenant"] == "Company B"]
        seed += 1
    return docs[:n]


def bulk_insert(conn, tenant_id: int, docs: list[dict]) -> None:
    """Same rows app.ingest.add_document writes, but embedded in big batches
    (one document at a time is far too slow for thousands of documents)."""
    role_ids = dict(conn.execute("SELECT name, id FROM roles WHERE tenant_id = %s", (tenant_id,)).fetchall())
    doc_ids = [r[0] for r in conn.execute(
        "SELECT nextval('documents_id_seq') FROM generate_series(1, %s)", (len(docs),)).fetchall()]
    chunk_rows = []
    for doc_id, d in zip(doc_ids, docs):
        chunk_rows += [(doc_id, i, text) for i, text in enumerate(chunk_text(d["content"]))]
    print(f"  embedding {len(chunk_rows)} chunks...")
    vectors = embed_texts([text for _, _, text in chunk_rows])
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO documents (id, tenant_id, title, content, current_version, source) "
            "VALUES (%s, %s, %s, %s, 1, 'benchmark')",
            [(doc_id, tenant_id, d["title"], d["content"]) for doc_id, d in zip(doc_ids, docs)])
        cur.executemany(
            "INSERT INTO document_roles (document_id, role_id, tenant_id) VALUES (%s, %s, %s)",
            [(doc_id, role_ids[r], tenant_id) for doc_id, d in zip(doc_ids, docs) for r in d["roles"]])
        cur.executemany(
            "INSERT INTO document_chunks (document_id, tenant_id, version, chunk_index, content, embedding) "
            "VALUES (%s, %s, 1, %s, %s, %s)",
            [(doc_id, tenant_id, i, text, vec) for (doc_id, i, text), vec in zip(chunk_rows, vectors)])


def percentile(values: list[float], p: float) -> float:
    values = sorted(values)
    return round(values[min(len(values) - 1, int(len(values) * p))], 2)


def run_config(conn, name, users, allowed, questions, vectors, exact=None) -> tuple[dict, dict]:
    latencies, recalls, short, leaks, results, by_user = [], [], 0, 0, {}, {}
    for email, user in users.items():
        user_latencies = []
        for qi in range(len(questions)):
            with tenant_context(conn, user):
                if name == "hnsw+iter":
                    conn.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
                start = time.perf_counter()
                rows = conn.execute(AUTHORIZED_SEARCH_SQL,
                                    {"user_id": user.user_id, "query_embedding": vectors[qi], "k": K}).fetchall()
                user_latencies.append((time.perf_counter() - start) * 1000)
            ids = [r[0] for r in rows]
            results[(email, qi)] = ids
            short += len(ids) < K
            leaks += sum(r[1] not in allowed[email] for r in rows)
            if exact is not None and exact[(email, qi)]:
                truth = set(exact[(email, qi)])
                recalls.append(len(truth & set(ids)) / len(truth))
        latencies += user_latencies
        by_user[email] = percentile(user_latencies, 0.50)
    summary = {
        "p50_ms": percentile(latencies, 0.50),
        "p95_ms": percentile(latencies, 0.95),
        "recall_at_k_vs_exact": round(statistics.mean(recalls), 4) if recalls else 1.0,
        "short_results": short,
        "leaked_chunks": leaks,
        "p50_ms_by_user": by_user,
    }
    return summary, results


def per_tenant_short(results, users_by_tenant) -> dict:
    return {t: sum(len(results[(e, qi)]) < K for (e, qi) in results if e in emails)
            for t, emails in users_by_tenant.items()}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--docs", type=int, default=6000, help="extra Company B documents to add (rolled back)")
    args = parser.parse_args()

    base = json.loads(DATASET.read_text(encoding="utf-8"))
    rng = random.Random(3)

    with get_admin_connection() as conn:  # one transaction; rolled back at the end
        register_vector(conn)
        tenant_ids = dict(conn.execute("SELECT name, id FROM tenants").fetchall())

        print(f"Adding {args.docs} Company B documents (temporary)...")
        t0 = time.time()
        bulk_insert(conn, tenant_ids["Company B"], extra_company_b_docs(args.docs))
        counts = dict(conn.execute(
            "SELECT t.name, count(*) FROM document_chunks c JOIN tenants t ON t.id = c.tenant_id GROUP BY t.name"))
        total_chunks = sum(counts.values())
        print(f"Chunks now: {counts} (total {total_chunks}) in {time.time() - t0:.0f}s")

        users, allowed, users_by_tenant = {}, {}, {}
        for email in ACCOUNTS:
            uid, tid, tname = conn.execute(
                "SELECT u.id, u.tenant_id, t.name FROM users u JOIN tenants t ON t.id = u.tenant_id WHERE u.email = %s",
                (email,)).fetchone()
            users[email] = TrustedUser(user_id=uid, tenant_id=tid)
            allowed[email] = {r[0] for r in conn.execute(GROUND_TRUTH_SQL, (uid,))}
            users_by_tenant.setdefault(tname, []).append(email)

        questions = [d["eval_question"] for d in rng.sample(base, QUERIES_PER_USER)]
        vectors = list(embed_texts(questions))  # embedded once, outside the timed part

        conn.execute("ANALYZE document_chunks")
        conn.execute("SET ROLE rag_app")  # from here on, RLS applies exactly as in the API
        out = {"extra_documents": args.docs, "chunks": counts, "total_chunks": total_chunks, "k": K,
               "queries": len(users) * len(questions), "configs": {}}

        print(f"\n{len(users)} users x {len(questions)} questions per configuration, k={K}")
        run_config(conn, "exact", users, allowed, questions, vectors)  # warm-up pass: fill caches, not timed
        summary, exact = run_config(conn, "exact", users, allowed, questions, vectors)
        out["configs"]["exact"] = summary
        out["configs"]["exact"]["short_by_tenant"] = per_tenant_short(exact, users_by_tenant)
        print(f"  exact      {summary}")

        conn.execute("RESET ROLE")
        t0 = time.time()
        conn.execute("SET LOCAL maintenance_work_mem = '256MB'")
        # A parallel build needs shared memory; Docker's default /dev/shm (64 MB) is too small.
        conn.execute("SET LOCAL max_parallel_maintenance_workers = 0")
        conn.execute("CREATE INDEX document_chunks_embedding_hnsw ON document_chunks "
                     "USING hnsw (embedding vector_cosine_ops)")
        conn.execute("ANALYZE document_chunks")
        out["index_build_seconds"] = round(time.time() - t0, 1)
        print(f"  (HNSW index built in {out['index_build_seconds']}s)")
        conn.execute("SET ROLE rag_app")

        # Does the planner pick the index for anyone? Checked for every user, since
        # the cheapest plan depends on how many chunks that user may read.
        out["index_used_by_planner"] = {}
        for email, user in users.items():
            with tenant_context(conn, user):
                plan = conn.execute("EXPLAIN " + AUTHORIZED_SEARCH_SQL,
                                    {"user_id": user.user_id, "query_embedding": vectors[0], "k": K}).fetchall()
            out["index_used_by_planner"][email] = any("document_chunks_embedding_hnsw" in r[0] for r in plan)

        for name in ("hnsw", "hnsw+iter"):
            summary, res = run_config(conn, name, users, allowed, questions, vectors, exact)
            summary["short_by_tenant"] = per_tenant_short(res, users_by_tenant)
            out["configs"][name] = summary
            print(f"  {name:<10} {summary}")

        conn.execute("RESET ROLE")
        out["readable_chunks_by_user"] = {
            email: conn.execute(
                "SELECT count(*) FROM document_chunks WHERE document_id = ANY(%s)", (list(allowed[email]),)
            ).fetchone()[0]
            for email in users
        }
        conn.rollback()
        print("\nRolled back: no benchmark data or index was kept.")

    print(f"Planner used the HNSW index: {out['index_used_by_planner']}")
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print(f"Saved {OUTPUT}")


if __name__ == "__main__":
    main()
