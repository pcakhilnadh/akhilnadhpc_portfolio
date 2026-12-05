"""Retrieval: find the portfolio chunks that answer a question.

Hybrid search in one SQL query over portfolio_chunks:
  - vector:    cosine distance between the question's embedding and each chunk (pgvector, HNSW)
  - full text: Postgres ts_rank over the chunk's tsvector (exact names like "XGBoost" or "NORA")
The two rankings are merged with reciprocal rank fusion (RRF): score = sum(1 / (60 + rank)).

Any failure (no database, embeddings down) returns no chunks, so the chat still answers,
just without portfolio context.
"""

import asyncio
import logging
import re
from dataclasses import dataclass

from sqlalchemy import text

from app.config import Settings
from app.db import get_engine
from app.embeddings import get_embedder
from app.llm import Message

log = logging.getLogger(__name__)

RRF_K = 60
CANDIDATES = 20  # per ranking, before fusion

_STOPWORDS = {
    "a", "an", "and", "are", "can", "did", "do", "does", "for", "from", "have", "how", "i", "in", "is",
    "it", "me", "my", "of", "on", "or", "tell", "the", "to", "what", "when", "where", "which", "who",
    "why", "with", "you", "your", "about", "any", "has", "was", "were", "this", "that", "there",
}

HYBRID_SQL = text(
    """
    WITH vec AS (
        SELECT id, row_number() OVER (ORDER BY embedding <=> CAST(:qvec AS vector)) AS rank
        FROM portfolio_chunks
        ORDER BY embedding <=> CAST(:qvec AS vector)
        LIMIT :candidates
    ),
    fts AS (
        SELECT id, row_number() OVER (ORDER BY ts_rank_cd(tsv, q) DESC) AS rank
        FROM portfolio_chunks, to_tsquery('english', :tsquery) AS q
        WHERE :tsquery <> '' AND tsv @@ q
        ORDER BY ts_rank_cd(tsv, q) DESC
        LIMIT :candidates
    )
    SELECT c.source, c.title, c.content,
           COALESCE(1.0 / (:rrf_k + vec.rank), 0) + COALESCE(1.0 / (:rrf_k + fts.rank), 0) AS score
    FROM portfolio_chunks c
    LEFT JOIN vec ON vec.id = c.id
    LEFT JOIN fts ON fts.id = c.id
    WHERE vec.id IS NOT NULL OR fts.id IS NOT NULL
    ORDER BY score DESC
    LIMIT :k
    """
)


@dataclass(frozen=True)
class Retrieved:
    source: str
    title: str
    content: str
    score: float


def keyword_query(question: str) -> str:
    """An OR full-text query from the question's words: 'which ml tools' -> 'ml | tools'.
    Only [a-z0-9] words go in, so the text can't inject tsquery operators."""
    words = [w for w in re.findall(r"[a-z0-9]+", question.lower()) if w not in _STOPWORDS and len(w) > 1]
    return " | ".join(dict.fromkeys(words))


_FOLLOW_UP = re.compile(
    r"\b(more|it|its|that|this|those|these|them|they|one|first|second|third|last|previous|else|also|same|there)\b",
    re.IGNORECASE,
)


def search_text(question: str, history: list[Message]) -> str:
    """Follow-ups ("tell me more about the first one", "which tools?") borrow the previous
    question's words, since on their own they don't say what they're about."""
    words = len(question.split())
    if words <= 3 or (words <= 8 and _FOLLOW_UP.search(question)):
        previous = next((t["content"] for t in reversed(history) if t["role"] == "user"), "")
        if previous:
            return f"{previous} {question}"
    return question


def _search(qvec: list[float], tsquery: str, k: int) -> list[Retrieved]:
    engine = get_engine()
    if engine is None:
        return []
    params = {
        "qvec": "[" + ",".join(f"{x:.7f}" for x in qvec) + "]",
        "tsquery": tsquery,
        "candidates": CANDIDATES,
        "rrf_k": RRF_K,
        "k": k,
    }
    with engine.connect() as connection:
        rows = connection.execute(HYBRID_SQL, params).all()
    return [Retrieved(r.source, r.title, r.content, float(r.score)) for r in rows]


async def retrieve(question: str, history: list[Message], s: Settings) -> list[Retrieved]:
    if not s.rag_enabled or get_engine() is None:
        return []
    try:
        embedder = get_embedder(s)
    except ValueError as err:
        log.error("rag: embedder misconfigured: %s", err)
        return []
    if embedder is None:
        return []
    query = search_text(question, history)
    try:
        qvec = (await embedder.embed([query], "query"))[0]
        return await asyncio.to_thread(_search, qvec, keyword_query(query), s.rag_top_k)
    except Exception as err:  # noqa: BLE001 - retrieval must never break the chat
        log.warning("rag: retrieval failed, answering without context: %s", err)
        return []


def as_context(chunks: list[Retrieved]) -> str:
    return "\n\n".join(f"[{c.source}] {c.title}\n{c.content}" for c in chunks)
