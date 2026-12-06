"""The HTTP API.

Run from the project root:
    uvicorn app.api:app --reload
Then open http://127.0.0.1:8000/docs for an interactive page.

Rules every endpoint follows:
  * Identity comes ONLY from the verified token (current_user). No request
    body or URL may carry a tenant id, user id or role; bodies reject unknown
    fields, so smuggling "tenant_id" in gets a 422 error.
  * Every database call runs as rag_app inside tenant_context(), so RLS
    applies on top of the app's own filters.
  * "Not allowed" and "doesn't exist" look the same (404), so users can't
    probe which document ids exist in other tenants.
"""

from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated, Iterator

import jwt
import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from app import audit
from app.auth import create_access_token, decode_access_token, verify_password
from app.db import make_app_pool
from app.embeddings import get_model
from app.ingest import add_document
from app.llm import AnswerModel, default_answer_model
from app.rag import answer_question
from app.retrieval import search_authorized
from app.security import TrustedUser, tenant_context

pool = make_app_pool()
_answer_model: AnswerModel | None = None


@asynccontextmanager
async def lifespan(_: FastAPI):
    pool.open(wait=True)
    get_model()  # load the embedding model once at startup, not on the first request
    global _answer_model
    _answer_model = default_answer_model()
    yield
    pool.close()


app = FastAPI(title="Permission-aware multi-tenant RAG", lifespan=lifespan)
bearer = HTTPBearer(auto_error=False)


# ---------- request / response shapes ---------------------------------------

class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")  # unknown fields are an error


class LoginRequest(StrictModel):
    tenant: str = Field(examples=["company-a"])
    email: str = Field(examples=["hr@companya.com"])
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class MeResponse(BaseModel):
    user_id: int
    email: str
    tenant: str
    roles: list[str]


class SearchRequest(StrictModel):
    query: str = Field(min_length=1, max_length=1000)
    k: int = Field(default=5, ge=1, le=20)
    min_similarity: float | None = Field(default=None, ge=-1, le=1)


class ChunkOut(BaseModel):
    chunk_id: int
    document_id: int
    title: str
    chunk_index: int
    content: str
    similarity: float


class DocumentSummary(BaseModel):
    id: int
    title: str | None
    version: int
    updated_at: datetime | None


class DocumentDetail(DocumentSummary):
    content: str
    roles: list[str]


class AskRequest(StrictModel):
    question: str = Field(min_length=1, max_length=1000)
    k: int = Field(default=6, ge=1, le=12)


class CitationOut(BaseModel):
    document_id: int
    title: str
    chunk_id: int
    cited_text: str


class AskResponse(BaseModel):
    answer: str
    citations: list[CitationOut]
    retrieved_chunk_ids: list[int]
    model: str | None


class AuditEntry(BaseModel):
    created_at: datetime
    request_id: str
    user_id: int | None
    action: str
    outcome: str
    query_sha256: str | None
    document_ids: list[int]
    metadata: dict


class CreateDocumentRequest(StrictModel):
    title: str = Field(min_length=1, max_length=300)
    content: str = Field(min_length=1, max_length=200_000)
    roles: list[str] = Field(min_length=1)


# ---------- dependencies -----------------------------------------------------

def get_conn() -> Iterator[psycopg.Connection]:
    with pool.connection() as conn:
        yield conn


Conn = Annotated[psycopg.Connection, Depends(get_conn)]

UNAUTHORIZED = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Not authenticated",
    headers={"WWW-Authenticate": "Bearer"},
)


def current_user(conn: Conn, creds: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> TrustedUser:
    """The ONLY place a TrustedUser is created in the API."""
    if creds is None:
        raise UNAUTHORIZED
    try:
        user = decode_access_token(creds.credentials)
    except jwt.InvalidTokenError:
        raise UNAUTHORIZED
    # The token was valid when issued; make sure the user still exists in that
    # tenant (deleted users must lose access before their token expires).
    with tenant_context(conn, user):
        if conn.execute("SELECT 1 FROM users WHERE id = %s", (user.user_id,)).fetchone() is None:
            raise UNAUTHORIZED
    return user


User = Annotated[TrustedUser, Depends(current_user)]


def get_answer_model() -> AnswerModel:
    """Overridable in tests (app.dependency_overrides) so they never call a paid API."""
    return _answer_model or default_answer_model()


LLM = Annotated[AnswerModel, Depends(get_answer_model)]


def log(conn: psycopg.Connection, user: TrustedUser, request_id, **fields) -> None:
    with tenant_context(conn, user):
        audit.record(conn, request_id=request_id, tenant_id=user.tenant_id, user_id=user.user_id, **fields)


def role_names(conn: psycopg.Connection, user: TrustedUser) -> list[str]:
    with tenant_context(conn, user):
        rows = conn.execute(
            """
            SELECT r.name FROM user_roles ur JOIN roles r ON r.id = ur.role_id
            WHERE ur.user_id = %s ORDER BY r.name
            """,
            (user.user_id,),
        ).fetchall()
    return [r[0] for r in rows]


# ---------- endpoints --------------------------------------------------------

@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/auth/login", response_model=TokenResponse)
def login(body: LoginRequest, conn: Conn) -> TokenResponse:
    row = conn.execute("SELECT user_id, tenant_id, password_hash FROM auth_lookup_user(%s, %s)",
                       (body.tenant, body.email)).fetchone()
    ok = verify_password(row[2] if row else None, body.password)
    audit.record_login(conn, audit.new_request_id(), body.tenant, row[0] if row else None, ok)
    # One generic error for "no such tenant", "no such user" and "wrong
    # password", so attackers can't learn which emails exist.
    if not ok:
        raise HTTPException(status_code=401, detail="Invalid tenant, email or password")
    return TokenResponse(access_token=create_access_token(TrustedUser(user_id=row[0], tenant_id=row[1])))


@app.get("/me", response_model=MeResponse)
def me(user: User, conn: Conn) -> MeResponse:
    with tenant_context(conn, user):
        email, tenant = conn.execute(
            "SELECT u.email, t.name FROM users u JOIN tenants t ON t.id = u.tenant_id WHERE u.id = %s",
            (user.user_id,),
        ).fetchone()
    return MeResponse(user_id=user.user_id, email=email, tenant=tenant, roles=role_names(conn, user))


@app.post("/search", response_model=list[ChunkOut])
def search(body: SearchRequest, user: User, conn: Conn) -> list[ChunkOut]:
    results = search_authorized(conn, user, body.query, k=body.k, min_similarity=body.min_similarity)
    log(conn, user, audit.new_request_id(), action="search", outcome="allowed" if results else "no_results",
        query=body.query, document_ids=[r.document_id for r in results], chunk_ids=[r.chunk_id for r in results])
    return [
        ChunkOut(chunk_id=r.chunk_id, document_id=r.document_id, title=r.title,
                 chunk_index=r.chunk_index, content=r.content, similarity=round(r.similarity, 4))
        for r in results
    ]


# The app filter (tenant + EXISTS role check) is written out even though RLS
# enforces the same thing: two independent walls.
_READABLE_DOCS = """
    FROM documents d
    WHERE d.tenant_id = %(tenant_id)s
      AND EXISTS (
            SELECT 1 FROM document_roles dr
            JOIN user_roles ur ON ur.role_id = dr.role_id AND ur.tenant_id = dr.tenant_id
            WHERE dr.document_id = d.id AND ur.user_id = %(user_id)s
      )
"""


@app.get("/documents", response_model=list[DocumentSummary])
def list_documents(
    user: User,
    conn: Conn,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> list[DocumentSummary]:
    with tenant_context(conn, user):
        rows = conn.execute(
            "SELECT d.id, d.title, d.current_version, d.updated_at" + _READABLE_DOCS
            + " ORDER BY d.id LIMIT %(limit)s OFFSET %(offset)s",
            {"tenant_id": user.tenant_id, "user_id": user.user_id, "limit": limit, "offset": offset},
        ).fetchall()
    return [DocumentSummary(id=r[0], title=r[1], version=r[2], updated_at=r[3]) for r in rows]


@app.get("/documents/{document_id}", response_model=DocumentDetail)
def get_document(document_id: int, user: User, conn: Conn) -> DocumentDetail:
    with tenant_context(conn, user):
        row = conn.execute(
            "SELECT d.id, d.title, d.current_version, d.updated_at, d.content" + _READABLE_DOCS + " AND d.id = %(doc)s",
            {"tenant_id": user.tenant_id, "user_id": user.user_id, "doc": document_id},
        ).fetchone()
        roles = [r[0] for r in conn.execute(
            "SELECT r.name FROM document_roles dr JOIN roles r ON r.id = dr.role_id WHERE dr.document_id = %s ORDER BY r.name",
            (document_id,),
        )] if row else []
    # Log AFTER the read transaction has finished. Raising the 404 inside it
    # would roll back the audit row together with everything else.
    if row is None:
        # Not visible: missing, another tenant's, or not this user's role.
        # Logged so admins can spot id-guessing.
        log(conn, user, audit.new_request_id(), action="document_view", outcome="not_found",
            metadata={"requested_id": document_id})
        raise HTTPException(status_code=404, detail="Document not found")
    log(conn, user, audit.new_request_id(), action="document_view", outcome="allowed", document_ids=[document_id])
    return DocumentDetail(id=row[0], title=row[1], version=row[2], updated_at=row[3], content=row[4], roles=roles)


@app.post("/documents", response_model=DocumentSummary, status_code=201)
def create_document(body: CreateDocumentRequest, user: User, conn: Conn) -> DocumentSummary:
    if "Admin" not in role_names(conn, user):
        log(conn, user, audit.new_request_id(), action="document_create", outcome="denied")
        raise HTTPException(status_code=403, detail="Only Admin users can upload documents")
    with tenant_context(conn, user):
        try:
            # tenant comes from the token, never from the request.
            doc_id = add_document(conn, user.tenant_id, body.title, body.content, body.roles)
        except ValueError as e:  # unknown role names for this tenant
            raise HTTPException(status_code=422, detail=str(e))
        row = conn.execute("SELECT current_version, updated_at FROM documents WHERE id = %s", (doc_id,)).fetchone()
        audit.record(conn, request_id=audit.new_request_id(), tenant_id=user.tenant_id, user_id=user.user_id,
                     action="document_create", outcome="allowed", document_ids=[doc_id],
                     metadata={"roles": sorted(body.roles)})
    # row is None if the admin gave the document roles that exclude Admin.
    return DocumentSummary(id=doc_id, title=body.title, version=row[0] if row else 1, updated_at=row[1] if row else None)


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest, user: User, conn: Conn, llm: LLM) -> AskResponse:
    """Answer a question from the user's authorized documents, with citations."""
    result = answer_question(conn, user, body.question, llm, k=body.k)
    log(conn, user, audit.new_request_id(), action="ask",
        outcome="allowed" if result.retrieved else "no_results",
        query=body.question,
        document_ids=[r.document_id for r in result.retrieved],
        chunk_ids=[r.chunk_id for r in result.retrieved],
        metadata={"model": result.model, "llm_called": result.llm_called,
                  "cited_chunk_ids": sorted({c.chunk_id for c in result.citations})})
    return AskResponse(
        answer=result.answer,
        citations=[CitationOut(document_id=c.document_id, title=c.title, chunk_id=c.chunk_id,
                               cited_text=c.cited_text) for c in result.citations],
        retrieved_chunk_ids=[r.chunk_id for r in result.retrieved],
        model=result.model,
    )


@app.get("/audit", response_model=list[AuditEntry])
def audit_log(user: User, conn: Conn, limit: int = Query(50, ge=1, le=500)) -> list[AuditEntry]:
    """Recent audit entries for the caller's tenant. Admin only (also enforced by RLS)."""
    if "Admin" not in role_names(conn, user):
        raise HTTPException(status_code=403, detail="Only Admin users can read the audit log")
    with tenant_context(conn, user):
        rows = conn.execute(
            """
            SELECT created_at, request_id::text, user_id, action, outcome, query_sha256, document_ids, metadata
            FROM audit_logs ORDER BY id DESC LIMIT %s
            """,
            (limit,),
        ).fetchall()
    return [AuditEntry(created_at=r[0], request_id=r[1], user_id=r[2], action=r[3], outcome=r[4],
                       query_sha256=r[5], document_ids=r[6], metadata=r[7]) for r in rows]
