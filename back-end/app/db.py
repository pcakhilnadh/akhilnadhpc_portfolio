"""Database connection (Supabase Postgres via SQLAlchemy + psycopg 3).

Today the app only checks that the database is reachable (/api/v1/health). No tables yet.

TODO (chat log): save every chat turn so visitors' questions and the model's answers can be
reviewed later. One flat table is enough to start, no relations:
    chat_messages(
        id, created_at,
        session_id,            -- random id per open chat, generated in the browser
        question, reply,
        guard_category, guard_layer, guard_reason,
        provider, model,
        input_tokens, output_tokens,   -- needs usage reported by app/llm.py providers
        latency_ms, ip_hash            -- hash, never the raw IP
    )
Steps: add SQLAlchemy models + Alembic migrations (as in MyMoney), make the providers in
app/llm.py return token usage, then write one row in app/routers/chat.py after each reply
(in the background, so a slow insert never delays the answer).
"""

import logging
from functools import lru_cache

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from app.config import settings

log = logging.getLogger(__name__)


def normalize_url(url: str) -> str:
    """Use the psycopg 3 driver for plain postgres:// / postgresql:// URLs."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


@lru_cache(maxsize=1)
def get_engine() -> Engine | None:
    """The shared engine, or None when DATABASE_URL isn't set."""
    if not settings.database_url:
        return None
    return create_engine(
        normalize_url(settings.database_url),
        # Supabase's pooler (port 6543) already pools connections, and serverless
        # instances come and go, so don't keep our own pool.
        poolclass=NullPool,
        connect_args={
            "connect_timeout": 5,
            # The transaction pooler can't keep server-side prepared statements.
            "prepare_threshold": None,
        },
    )


def database_status() -> str:
    """"connected", "disconnected" or "not configured"."""
    engine = get_engine()
    if engine is None:
        return "not configured"
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError as err:
        log.error("database: %s", err.__class__.__name__)
        return "disconnected"
    return "connected"
