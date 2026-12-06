"""Retrieval-augmented answers: authorized retrieval, then generation.

Pipeline:
  1. search_authorized() returns only chunks this user may read (query
     filters + RLS).
  2. Too-weak matches are dropped (min_similarity). If nothing is left, we
     answer "not found" WITHOUT calling the LLM at all.
  3. The surviving chunks go to the LLM as cited documents.
  4. Every citation is mapped back to a chunk we sent. Anything that doesn't
     map is discarded, so a citation can only ever point at a chunk the user
     was allowed to see.
"""

from dataclasses import dataclass

import psycopg

from app.llm import AnswerModel, SourceChunk
from app.retrieval import RetrievedChunk, search_authorized
from app.security import TrustedUser

NOT_FOUND = "I couldn't find that in the documents you have access to."


@dataclass
class AnswerCitation:
    document_id: int
    title: str
    chunk_id: int
    cited_text: str


@dataclass
class RagAnswer:
    answer: str
    citations: list[AnswerCitation]
    retrieved: list[RetrievedChunk]
    model: str | None
    llm_called: bool


def answer_question(
    conn: psycopg.Connection,
    user: TrustedUser,
    question: str,
    llm: AnswerModel,
    k: int = 6,
    min_similarity: float = 0.3,
) -> RagAnswer:
    retrieved = search_authorized(conn, user, question, k=k, min_similarity=min_similarity)
    if not retrieved:
        return RagAnswer(answer=NOT_FOUND, citations=[], retrieved=[], model=None, llm_called=False)

    sources = [SourceChunk(r.chunk_id, r.document_id, r.title, r.content) for r in retrieved]
    result = llm.answer(question, sources)

    citations: list[AnswerCitation] = []
    seen: set[tuple[int, str]] = set()
    for c in result.citations:
        if not 0 <= c.source_index < len(sources):
            continue  # points at nothing we sent: drop it
        s = sources[c.source_index]
        key = (s.chunk_id, c.cited_text)
        if key not in seen:
            seen.add(key)
            citations.append(AnswerCitation(s.document_id, s.title, s.chunk_id, c.cited_text))

    return RagAnswer(answer=result.text or NOT_FOUND, citations=citations, retrieved=retrieved,
                     model=result.model, llm_called=True)
