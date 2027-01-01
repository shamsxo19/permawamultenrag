# permawamultenrag

**A permission-aware, multi-tenant RAG system.** Several companies share one database and one API, and every user can only search, read and get answers from the documents their roles allow.

Most RAG demos answer "can the model find the right passage?". This project answers a harder one: **can it find the right passage without ever touching a passage the user isn't allowed to see?** Access control is enforced *before* similarity ranking, enforced *twice* (in the application's SQL and again by Postgres Row-Level Security), and checked by adversarial tests.

```
FastAPI · PostgreSQL 17 + pgvector · Row-Level Security · psycopg 3
sentence-transformers (all-MiniLM-L6-v2) · argon2id · JWT · Groq Llama 3.3 / Claude · pytest
```

[![tests](https://github.com/shamsxo19/permawamultenrag/actions/workflows/tests.yml/badge.svg)](https://github.com/shamsxo19/permawamultenrag/actions/workflows/tests.yml)

## Results

Measured on the 500-document, 2-tenant synthetic dataset (1,226 chunks) on a laptop CPU. Rerun them with `python -m scripts.eval_retrieval` and `python -m scripts.benchmark_hnsw`. Raw numbers are in [`results/`](results/).

| | |
|---|---|
| **Leaks** | **0** unauthorized chunks across **3,030** queries (6 users × 505 questions, including adversarial prompts), 30,300 returned chunks checked against independently computed ground truth |
| **Retrieval quality** | right document in the top 5 for **98.4%** of questions (hit@1 68%, MRR 0.80) |
| **Context for the LLM** | the exact answer text is inside the 6 chunks sent to the LLM for **98.2%** of questions |
| **Search latency** | **28 ms p50 / 64 ms p95**, end to end (question embedding + authorized search) |
| **RLS overhead fix** | per-query policy evaluation ([`db/07`](db/07_rls_performance.sql)) cut search latency from 122 ms to 28 ms p50, and the test suite from 61 s to 17 s, with identical security results |

hit@1 is lower than hit@5 on purpose: each tenant has many near-identical documents (the same leave policy for 12 different teams), so the right team's document has to beat its siblings.

---

## How a question is answered

```mermaid
flowchart LR
    U[User] -->|tenant + email + password| L["/auth/login<br/>argon2id verify"]
    L -->|signed JWT: user id + tenant id| U
    U -->|Bearer JWT + question| A["/ask"]
    A --> V[Verify JWT<br/>user still exists?]
    V --> T["tenant_context()<br/>SET LOCAL tenant + user"]
    T --> Q["Authorized vector search<br/>tenant + role filter BEFORE ranking"]
    Q --> R[("Postgres as rag_app<br/>RLS re-applies the same rules")]
    R -->|top-k allowed chunks| G{Similarity ≥ 0.3?}
    G -->|no| N["'Not found'<br/>LLM never called"]
    G -->|yes| M[LLM writes a cited answer]
    M --> C[Drop any citation that<br/>doesn't point at a sent chunk]
    C --> AU[(Append-only audit log)]
    AU --> U
```

## Security model

The core rule: **identity comes only from the verified token, and authorization happens inside the database query.** Nothing in a request body or URL can name a tenant, user or role.

### Two independent walls

| Wall | Where | What it does |
|---|---|---|
| **1. Application filter** | [`app/retrieval.py`](app/retrieval.py), [`app/api.py`](app/api.py) | Every query joins on the user's tenant and keeps a chunk only if one of the user's roles is allowed on its parent document (`EXISTS` on `document_roles × user_roles`). Filtering happens before `ORDER BY distance`, so we never fetch the globally nearest chunks and filter afterwards. |
| **2. Row-Level Security** | [`db/04_row_level_security.sql`](db/04_row_level_security.sql) | The API connects as `rag_app`: not a superuser, no `BYPASSRLS`, owns no tables. `FORCE ROW LEVEL SECURITY` is on for every table. A permissive tenant policy plus a **restrictive** role policy (ANDed, not ORed) means that even a query that forgets its filters cannot return another tenant's rows or a document outside the user's roles. |

If either wall had a bug, the other would still hold. `scripts/verify_rls.py` attacks wall 2 on its own with unfiltered queries.

### Details that matter

- **Fail closed.** The tenant and user are set per transaction with `set_config(..., true)` (the parameterized form of `SET LOCAL`). With no context, the RLS helper functions return `NULL`, `NULL` matches nothing, and queries see zero rows. Because the settings vanish at commit, a pooled connection can't carry one user's identity into the next request.
- **Chunks inherit permissions.** Chunks have no ACL of their own; they are checked through their parent document at query time. Revoking a role hides every chunk of that document at once.
- **Versioning without mixed reads.** An update writes new chunks as `version + 1` and bumps `current_version` in one transaction. Searches see the old text or the new text, never both. Old versions are kept as history but never searched.
- **Composite foreign keys** (`(user_id, tenant_id)`, `(role_id, tenant_id)`, `(document_id, tenant_id)`) make it impossible to give a user a role from another tenant or attach a chunk to another tenant's document.
- **Login without leaking hashes.** `rag_app` has a column-level grant that excludes `password_hash`. Login goes through one narrow `SECURITY DEFINER` function with a pinned `search_path` (which blocks schema-hijacking attacks on definer functions).
- **No user enumeration.** Unknown tenant, unknown email and wrong password return the same error, and verification runs against a dummy argon2 hash when the user doesn't exist, so response timing gives nothing away. A forbidden document and a missing one both return `404`.
- **JWT hardening.** HS256 is pinned (so `alg: none` tokens are rejected), `exp`, `iat`, `iss` and `aud` are required, the secret must be at least 32 characters, and each request re-checks that the user still exists.
- **Strict request bodies.** Pydantic models use `extra="forbid"`, so smuggling `"tenant_id"` into a request gets a `422`.
- **The LLM is not a security boundary.** It only ever receives chunks that already passed both walls. The prompt treats documents as reference material rather than instructions (to blunt prompt injection), but even a fully jailbroken model can only repeat text the user was already allowed to read. Every citation is mapped back to a chunk that was actually sent, and invented `[S7]` markers are removed.
- **Weak matches never reach the LLM.** If nothing clears the similarity threshold, the API answers "not found" without calling the model.
- **RLS that doesn't cost a function call per row.** `EXPLAIN ANALYZE` showed the original policies calling `app_can_read_document()` once for every document and chunk a query touched (functions with a `SET` clause are never inlined). [`db/07_rls_performance.sql`](db/07_rls_performance.sql) rewrites them so the tenant id and the user's readable document set are computed once per query (an InitPlan plus a hashed subplan), with the same rules.
- **Append-only audit log.** Every login, search, ask, document view and upload is recorded with its outcome. Questions are stored as a SHA-256 hash plus length, and content only as document/chunk ids, so the log never becomes a second copy of sensitive text. `rag_app` can `INSERT` but never `UPDATE` or `DELETE`; only a tenant's Admins can read that tenant's log.

## Repository layout

```
app/
  api.py          FastAPI app: endpoints, auth dependency, strict request models
  auth.py         argon2id passwords, JWT issue/verify
  security.py     TrustedUser + tenant_context() (per-transaction RLS settings)
  retrieval.py    permission-aware pgvector search
  rag.py          retrieve → threshold → generate → validate citations
  llm.py          Groq / Claude / offline extractive answer models
  chunking.py     sentence-aware, overlapping chunks (~80 words)
  embeddings.py   all-MiniLM-L6-v2, 384-dim, normalized
  ingest.py       add/update documents, roles and chunks atomically
  audit.py        audit records (ids and hashes only)
  db.py           app login vs admin login, connection pool
db/               SQL migrations (00 → 07), applied automatically on a fresh database
scripts/
  setup.py          one-command setup from a fresh clone
  eval_retrieval.py quality (hit@k, MRR, context@6) + leak check
  benchmark_hnsw.py scaling benchmark (rolled back, nothing kept)
  verify_rls.py     attacks on Row-Level Security alone
  ...               dataset generation, loading, demo
results/          saved eval and benchmark output
tests/            API, auth, RAG and audit tests (run against a live database)
prototype/        the original in-memory proof of concept
.github/workflows CI: fresh setup → tests → RLS attacks → eval
```

## Running it locally

**Requirements:** Docker Desktop (running), Python 3.11+, and optionally a free [Groq API key](https://console.groq.com/keys). Without any key the app uses an offline extractive answer model, so everything still runs.

```powershell
python -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install torch --index-url https://download.pytorch.org/whl/cpu   # CPU-only build, much smaller
pip install -r requirements.txt
python -m scripts.setup
```

`scripts.setup` takes about two minutes on a laptop and is safe to run again. It:

1. creates `.env` from `.env.example` and fills in random secrets (database passwords, `JWT_SECRET`, the demo password). They are written to `.env` only, never printed;
2. starts Postgres with `docker compose`. On a fresh volume, Postgres applies every migration in `db/` by itself (`00_extensions.sql` … `07_rls_performance.sql`);
3. enables the restricted `rag_app` login, gives the demo users argon2 hashes, generates the 500-document dataset, and chunks and embeds it;
4. prints a connection check, showing that `rag_app` sees **zero rows** until a user context is set.

Add a `GROQ_API_KEY` to `.env` for LLM answers. Then:

```powershell
uvicorn app.api:app --reload                    # interactive docs at http://127.0.0.1:8000/docs
python -m scripts.ask_demo hr@companya.com "How many days of annual leave does the Sales team get?"
pytest                                          # API, auth, RAG and audit tests
python -m scripts.eval_retrieval                # retrieval quality + leak check
python -m scripts.benchmark_hnsw                # vector index benchmark (rolled back, nothing kept)
```

> Already have a database from before `scripts.setup` existed? Postgres only auto-applies `db/` on an empty volume, so apply the new migration by hand:
> `cmd /c "docker exec -i permission-rag-db psql -v ON_ERROR_STOP=1 -U rag_user -d permission_rag < db/07_rls_performance.sql"`

### Demo data

Two tenants with overlapping topics but **different facts**, so a cross-tenant leak shows up as the wrong company's number in an answer:

| Tenant (slug) | Roles | Demo users |
|---|---|---|
| Company A (`company-a`) | HR, Finance, Admin | `hr@companya.com`, `finance@companya.com`, `admin@companya.com` |
| Company B (`company-b`) | Engineering, HR, Admin | `hr@companyb.com`, `engineering@companyb.com`, `admin@companyb.com` |

All demo users share the password `seed_auth` writes to `DEMO_USER_PASSWORD` in `.env`. Each of the 500 synthetic documents is visible to one department plus Admin, to all staff, or to Admin only (confidential).

## API

| Method | Path | Who | What |
|---|---|---|---|
| `GET` | `/health` | anyone | liveness check |
| `POST` | `/auth/login` | anyone | `{tenant, email, password}` → bearer token |
| `GET` | `/me` | any user | identity and roles, read from the database |
| `POST` | `/search` | any user | top-k authorized chunks with similarity scores |
| `POST` | `/ask` | any user | cited answer from authorized chunks |
| `GET` | `/documents` | any user | documents the user may read (paginated) |
| `GET` | `/documents/{id}` | any user | one document, `404` if missing *or* forbidden |
| `POST` | `/documents` | Admin | upload a document with its allowed roles; chunked and embedded on write |
| `GET` | `/audit` | Admin | the tenant's recent audit entries |

```powershell
$token = (Invoke-RestMethod -Method Post http://127.0.0.1:8000/auth/login -ContentType application/json `
  -Body '{"tenant":"company-a","email":"hr@companya.com","password":"<DEMO_USER_PASSWORD>"}').access_token
Invoke-RestMethod -Method Post http://127.0.0.1:8000/ask -Headers @{Authorization="Bearer $token"} `
  -ContentType application/json -Body '{"question":"What is the travel per diem?"}'
```

## Answer models

Set `LLM_PROVIDER` in `.env`, or leave it empty to pick automatically (Groq, then Claude, then offline).

| Provider | Model | Citations |
|---|---|---|
| `groq` (default when a key is set) | Llama 3.3 70B, temperature 0 | Sources numbered `[S1]…[Sn]`; markers are validated and invalid ones stripped |
| `anthropic` | Claude Haiku | Native document citations |
| `extractive` | none (offline) | Best chunk's first sentence, for tests and demos without a key |

## Tests

48 test cases across four files, run against the live database through the real API (`pytest`, about 20 seconds). [CI](.github/workflows/tests.yml) runs them on every push, on a fresh database built by the same `scripts.setup` command, followed by the RLS attack script, the retrieval leak checks and the eval, which fails the build on any leak. The answer model is swapped for a recording stub, so tests never call a paid API and can check exactly what the model was sent.

- **Access:** search and document listing match an independently computed ground truth; another tenant's document and a same-tenant document outside your roles both return `404`; `tenant_id` in a body is rejected; non-admins can't upload; admins can't assign another tenant's roles.
- **Auth:** wrong password, unknown user and wrong tenant look identical; garbage, tampered-tenant, `alg: none`, expired, deleted-user and mismatched-tenant tokens are all rejected.
- **RAG:** the LLM never receives unauthorized chunks; citations only point at sent chunks; invented markers are removed; off-topic questions never reach the LLM.
- **Audit:** questions are stored only as hashes; failed logins and denied views are logged; only Admins read the log, and only their own tenant's; the app login can't alter, delete or forge audit rows.

Ground truth is always computed with the admin login, outside RLS, so RLS can't hide a mistake from the test. Two more scripts check the walls directly: `python -m scripts.verify_retrieval` and `python -m scripts.verify_rls`.

## Scaling: does it need a vector index?

[`scripts/benchmark_hnsw.py`](scripts/benchmark_hnsw.py) grows Company B by 6,000 documents to **15,887 chunks**, inside a transaction that is rolled back. Company A stays small, which is the case that can break filtered approximate search. It then compares exact search, an HNSW index, and HNSW with pgvector 0.8's iterative scans, all as `rag_app` with RLS on.

| User | Chunks they may read | Search p50 (database only) |
|---|---|---|
| Company A users | 267 – 617 | ~14 ms |
| `hr@` / `engineering@companyb.com` | 6,587 – 7,559 | ~30 – 46 ms |
| `admin@companyb.com` | 15,270 | ~77 ms |

**Finding: Postgres never chose the HNSW index, for any user.** Because the query starts from the user's roles, the planner reads only the chunks that user may see and ranks them exactly. So cost scales with **what one user can read, not the size of the table**: Company A's latency was unchanged by Company B growing 25×. Every configuration returned the same results, with recall 1.0 against exact search, no short result lists and 0 leaks. The latency differences between configurations were run-to-run noise, since the plan was identical.

An index becomes worth it once a single user can read on the order of 100k chunks. Using it would mean reshaping the query so the planner orders `document_chunks` by distance directly, and turning on `hnsw.iterative_scan`. Otherwise the post-index permission filter can return fewer than k results for users who can see only a small share of the table.

## Known limitations

- **Small, synthetic dataset.** Quality numbers come from generated documents with one templated question each. Real documents and real questions would score lower, and the chunk size (80 words) and similarity threshold (0.3) haven't been tuned against them.
- **No vector index.** Fine up to tens of thousands of readable chunks per user (see above), not beyond.
- **Admin is a role name.** Admin-only endpoints check for a role literally named `Admin`, rather than a separate permissions table.
- **No document update endpoint.** Versioned updates exist in `app/ingest.py` but aren't exposed through the API.

## Roadmap

- Evaluate on a public QA dataset alongside the synthetic one, then tune chunk size and the threshold
- Index-friendly query shape with `hnsw.iterative_scan`, benchmarked at 100k+ chunks per tenant
- Document update and delete endpoints, plus role-change and revocation tests
