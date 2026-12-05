"""Embeddings connector (the EMBED role in app/config.py).

Calls any OpenAI-compatible POST {base_url}/embeddings. For NVIDIA's retrieval models set
EMBED_INPUT_TYPE=true (stored text is embedded as "passage", questions as "query") and
EMBED_DIMENSIONS to shorten vectors (pgvector's HNSW index takes at most 2000 dimensions).

TODO (RAG):
  - Indexing script (back-end/scripts/index_portfolio.py): split front-end/src/data/*.json
    into one chunk per project / job / skill group / certificate / degree / bio, NEVER
    personal.json; embed them as "passage"; upsert into Supabase, re-embedding only chunks
    whose content hash changed.
  - Supabase tables (Alembic migration): `create extension vector`, then
    portfolio_chunks(id, source, title, content, content_hash, updated_at,
    embedding vector(EMBED_DIMENSIONS), tsv tsvector) with an HNSW (cosine) index on
    embedding and a GIN index on tsv.
  - Retrieval: embed the question as "query", take the top 5 by cosine distance and by
    full-text rank, merge with reciprocal rank fusion, pass them to
    persona.system_prompt(context=...).
"""

from typing import Literal

import httpx

from app.config import Settings

TIMEOUT = httpx.Timeout(20.0, connect=5.0)


class EmbeddingError(Exception):
    """The embeddings API could not be reached or returned something unusable."""


class Embedder:
    def __init__(self, s: Settings):
        c = s.connector("embed")
        if not c.base_url or not c.model:
            raise ValueError("EMBED_PROVIDER=openai needs EMBED_BASE_URL and EMBED_MODEL")
        self.url = f"{c.base_url.rstrip('/')}/embeddings"
        self.headers = {"Authorization": f"Bearer {c.api_key}"} if c.api_key else {}
        self.model = c.model
        self.extra_body = c.extra_body
        self.dimensions = s.embed_dimensions
        self.send_input_type = s.embed_input_type

    async def embed(self, texts: list[str], input_type: Literal["query", "passage"]) -> list[list[float]]:
        payload: dict = {"model": self.model, "input": texts, "encoding_format": "float"}
        if self.dimensions:
            payload["dimensions"] = self.dimensions
        if self.send_input_type:
            payload["input_type"] = input_type
        payload.update(self.extra_body)
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT) as client:
                res = await client.post(self.url, json=payload, headers=self.headers)
        except httpx.HTTPError as err:
            raise EmbeddingError(f"{self.model}: {err.__class__.__name__} {err}") from err
        if res.status_code != 200:
            raise EmbeddingError(f"{self.model} {res.status_code}: {res.text[:300]}")
        try:
            rows = sorted(res.json()["data"], key=lambda d: d.get("index", 0))
            vectors = [row["embedding"] for row in rows]
        except (KeyError, TypeError, ValueError) as err:
            raise EmbeddingError("unexpected response shape") from err
        if len(vectors) != len(texts):
            raise EmbeddingError(f"asked for {len(texts)} vectors, got {len(vectors)}")
        return vectors


def get_embedder(s: Settings) -> Embedder | None:
    return Embedder(s) if s.embed_provider == "openai" else None
