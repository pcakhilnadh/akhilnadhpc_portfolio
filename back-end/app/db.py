"""Database connection (Supabase Postgres via SQLAlchemy + psycopg 3).

Tables live in app/models.py and are created by Alembic migrations (back-end/migrations):
    cd back-end && uv run alembic upgrade head
"""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings

log = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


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
        # A couple of warm connections per instance: opening one to Supabase takes ~1 s.
        # Supabase's pooler (port 6543) does the real pooling behind them.
        pool_size=2,
        max_overflow=3,
        pool_pre_ping=True,
        pool_recycle=300,
        connect_args={
            "connect_timeout": 5,
            # The transaction pooler can't keep server-side prepared statements.
            "prepare_threshold": None,
        },
    )


@lru_cache(maxsize=1)
def _sessions() -> sessionmaker | None:
    engine = get_engine()
    return sessionmaker(engine, expire_on_commit=False) if engine else None


@contextmanager
def session_scope() -> Iterator[Session]:
    """A transaction: commits on success, rolls back on error."""
    factory = _sessions()
    if factory is None:
        raise RuntimeError("DATABASE_URL is not set")
    with factory() as session, session.begin():
        yield session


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
