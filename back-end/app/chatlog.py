"""Save each chat turn (the visitor's question and the avatar's reply) to Supabase.

A conversation is a chat_sessions row. Today it belongs to an anonymous browser (visitor_id,
a random id the front-end keeps in localStorage); once login exists, user_id is filled in
and the same rows become that user's history.

Saving never blocks or breaks the chat: it runs after the reply has streamed, in a worker
thread, and any error is only logged.
"""

import hashlib
import logging
import uuid
from dataclasses import dataclass, field

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from app.config import Settings
from app.db import get_engine, session_scope
from app.models import ChatMessage, ChatSession

log = logging.getLogger(__name__)


@dataclass
class Turn:
    session_id: uuid.UUID
    visitor_id: uuid.UUID | None
    user_id: uuid.UUID | None
    question: str
    reply: str
    guard_category: str
    guard_layer: str
    guard_reason: str
    ip_hash: str | None = None
    user_agent: str | None = None
    provider: str | None = None
    model: str | None = None
    fell_back: bool | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: int | None = None
    sources: list[dict] = field(default_factory=list)


def hash_ip(ip: str, salt: str) -> str | None:
    """Salted SHA-256: enough to spot abuse from one address, never the address itself."""
    if not ip or ip == "unknown":
        return None
    return hashlib.sha256(f"{salt}|{ip}".encode()).hexdigest()


def _own_session(db, turn: Turn) -> uuid.UUID:
    """The session to write into. A session id belongs to the browser (or user) that created
    it; if another one sends the same id, its messages go to a fresh session instead."""
    stmt = insert(ChatSession).values(
        id=turn.session_id,
        visitor_id=turn.visitor_id,
        user_id=turn.user_id,
        title=turn.question[:200],
        ip_hash=turn.ip_hash,
        user_agent=(turn.user_agent or "")[:300] or None,
    )
    db.execute(stmt.on_conflict_do_nothing(index_elements=[ChatSession.id]))
    owner = db.execute(select(ChatSession.visitor_id, ChatSession.user_id).where(ChatSession.id == turn.session_id)).one()
    if is_owner(owner.visitor_id, owner.user_id, turn.visitor_id, turn.user_id):
        db.execute(update(ChatSession).where(ChatSession.id == turn.session_id).values(last_message_at=func.now()))
        return turn.session_id
    fresh = uuid.uuid4()
    log.warning("chatlog: session %s belongs to someone else; using %s", turn.session_id, fresh)
    db.execute(
        insert(ChatSession).values(
            id=fresh, visitor_id=turn.visitor_id, user_id=turn.user_id, title=turn.question[:200], ip_hash=turn.ip_hash
        )
    )
    return fresh


def is_owner(
    session_visitor: uuid.UUID | None,
    session_user: uuid.UUID | None,
    visitor_id: uuid.UUID | None,
    user_id: uuid.UUID | None,
) -> bool:
    """A signed-in user owns their sessions; an anonymous browser owns sessions it started."""
    if session_user is not None:
        return session_user == user_id
    return visitor_id is not None and session_visitor == visitor_id


def save_turn(turn: Turn, s: Settings) -> None:
    if not s.chat_log_enabled or get_engine() is None:
        return
    try:
        with session_scope() as db:
            session_id = _own_session(db, turn)
            db.add_all(
                [
                    ChatMessage(
                        session_id=session_id,
                        user_id=turn.user_id,
                        role="user",
                        content=turn.question,
                        guard_category=turn.guard_category,
                        guard_layer=turn.guard_layer,
                        guard_reason=turn.guard_reason[:200] or None,
                    ),
                    ChatMessage(
                        session_id=session_id,
                        user_id=turn.user_id,
                        role="assistant",
                        content=turn.reply,
                        provider=turn.provider,
                        model=turn.model,
                        fell_back=turn.fell_back,
                        input_tokens=turn.input_tokens,
                        output_tokens=turn.output_tokens,
                        latency_ms=turn.latency_ms,
                        sources=turn.sources or None,
                    ),
                ]
            )
    except Exception as err:  # noqa: BLE001 - logging must never break the chat
        log.error("chatlog: could not save turn: %s", err)
