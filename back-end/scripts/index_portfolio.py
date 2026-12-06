"""Build the RAG index: chunk front-end/src/data/*.json, embed new or changed chunks with the
EMBED connector, upsert them into portfolio_chunks, and delete chunks whose source is gone.

    cd back-end
    uv run python -m scripts.index_portfolio            # incremental
    uv run python -m scripts.index_portfolio --dry-run  # show the chunks, touch nothing
    uv run python -m scripts.index_portfolio --force    # re-embed everything

Run it again whenever the site's data changes.
"""

import argparse
import asyncio
import time
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from app.config import settings
from app.db import session_scope
from app.embeddings import get_embedder
from app.indexing import build_chunks
from app.models import EMBEDDING_DIMENSIONS, PortfolioChunk, ProjectDetail

DATA_DIR = Path(__file__).resolve().parents[2] / "front-end" / "src" / "data"
BATCH = 16


def project_details() -> dict[str, dict]:
    """The private case-study fields from Supabase, so project chunks keep the full story."""
    with session_scope() as db:
        return {row.slug: dict(row.details) for row in db.query(ProjectDetail).all()}


async def main(dry_run: bool, force: bool) -> None:
    chunks = build_chunks(DATA_DIR, project_details())
    print(f"{len(chunks)} chunks from {DATA_DIR}")
    if dry_run:
        for c in chunks:
            print(f"--- {c.source} ({len(c.content)} chars)\n{c.title}\n{c.content[:300]}")
        return

    embedder = get_embedder(settings)
    if embedder is None:
        raise SystemExit("EMBED_PROVIDER is not set (back-end/.env)")
    dims = settings.embed_dimensions
    hashes = {c.source: c.content_hash(embedder.model, dims) for c in chunks}

    with session_scope() as db:
        existing = dict(db.execute(select(PortfolioChunk.source, PortfolioChunk.content_hash)).all())
    todo = [c for c in chunks if force or existing.get(c.source) != hashes[c.source]]
    gone = sorted(set(existing) - set(hashes))
    print(f"to embed: {len(todo)}, unchanged: {len(chunks) - len(todo)}, to delete: {len(gone)}")

    started = time.perf_counter()
    rows = []
    for i in range(0, len(todo), BATCH):
        batch = todo[i : i + BATCH]
        vectors = await embedder.embed([f"{c.title}\n{c.content}" for c in batch], "passage")
        for c, vector in zip(batch, vectors, strict=True):
            if len(vector) != EMBEDDING_DIMENSIONS:
                raise SystemExit(f"{embedder.model} returned {len(vector)} dims; the table expects {EMBEDDING_DIMENSIONS} (EMBED_DIMENSIONS)")
            rows.append(
                {
                    "source": c.source,
                    "kind": c.kind,
                    "title": c.title[:300],
                    "content": c.content,
                    "content_hash": hashes[c.source],
                    "embedding": vector,
                    "embed_model": embedder.model,
                }
            )
        print(f"  embedded {min(i + BATCH, len(todo))}/{len(todo)}")

    with session_scope() as db:
        if rows:
            stmt = insert(PortfolioChunk).values(rows)
            db.execute(
                stmt.on_conflict_do_update(
                    index_elements=[PortfolioChunk.source],
                    set_={
                        "kind": stmt.excluded.kind,
                        "title": stmt.excluded.title,
                        "content": stmt.excluded.content,
                        "content_hash": stmt.excluded.content_hash,
                        "embedding": stmt.excluded.embedding,
                        "embed_model": stmt.excluded.embed_model,
                        "updated_at": func.now(),
                    },
                )
            )
        if gone:
            db.execute(delete(PortfolioChunk).where(PortfolioChunk.source.in_(gone)))
        total = db.scalar(select(func.count()).select_from(PortfolioChunk))
    print(f"done in {time.perf_counter() - started:.1f}s; portfolio_chunks now has {total} rows")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    asyncio.run(main(args.dry_run, args.force))
