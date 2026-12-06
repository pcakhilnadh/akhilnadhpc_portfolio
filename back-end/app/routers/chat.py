"""POST /api/v1/chat: one visitor question in, the avatar's reply streamed back as plain text.

For each question:
  0. Quick answers (app/quick.py): greetings, "how are you", "recent projects", "how can I
     contact you" and other obvious questions are answered by rules, with no model call.
  1. The relevance guard (app/guard.py) decides whether the avatar should answer. Off-topic,
     secret-seeking, instruction-overriding or personal questions get a short in-character reply
     and never reach the chat model.
  2. Meanwhile, retrieval (app/rag.py) finds the portfolio chunks that answer it.
  3. The chat model (with fallback) answers from those chunks, streamed word by word.
  4. After the reply, the turn is saved to Supabase (app/chatlog.py) in the background.
"""

import asyncio
import logging
import time
import uuid
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from app import chatlog, guard, quick, rag
from app.config import settings
from app.llm import FallbackChat, LLMError, get_chat_provider
from app.persona import system_prompt
from app.ratelimit import RateLimiter

log = logging.getLogger(__name__)
router = APIRouter()
limiter = RateLimiter(settings.chat_per_minute, settings.chat_per_day)


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=500)
    history: list[Turn] = Field(default_factory=list, max_length=12)
    # Which conversation this is, and which browser it comes from (random ids made by the
    # front-end). Optional, so old clients still work; without them nothing is saved.
    session_id: uuid.UUID | None = None
    visitor_id: uuid.UUID | None = None


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    return forwarded.split(",")[0].strip() or (request.client.host if request.client else "unknown")


def conversation(body: ChatRequest) -> list[dict[str, str]]:
    """The last few turns plus the new question; it must start with a user turn."""
    turns = [t.model_dump() for t in body.history[-6:]]
    while turns and turns[0]["role"] != "user":
        turns.pop(0)
    return [*turns, {"role": "user", "content": body.message.strip()}]


async def spoken(text: str):
    """Stream a fixed reply word by word, so it arrives like a real one."""
    for word in text.split(" "):
        await asyncio.sleep(0.02)
        yield word + " "


def _ascii(value: str, limit: int = 300) -> str:
    """HTTP header values must be latin-1; keep them short and plain."""
    return value.encode("ascii", "ignore").decode()[:limit]


@router.post("/chat")
async def chat(body: ChatRequest, request: Request):
    ip = client_ip(request)
    if not limiter.allow(ip):
        return JSONResponse({"error": "Too many messages. Try again in a minute."}, status_code=429)

    started = time.perf_counter()
    turns = conversation(body)
    question, history = turns[-1]["content"], turns[:-1]

    # Obvious questions get a rule-based reply straight away: no guard, retrieval or model.
    ready = await asyncio.to_thread(quick.answer, question, settings)
    retrieval = None
    if ready:
        verdict = guard.Verdict("relevant", "rules", f"quick answer: {ready.intent}")
    else:
        # Retrieval runs while the guard decides; it's dropped if the question is blocked.
        retrieval = asyncio.create_task(rag.retrieve(question, history, settings))
        verdict = await guard.check(question, history, settings)
    log.info("chat guard: %s via %s (%s)", verdict.category, verdict.layer, verdict.reason)
    guard_headers = {
        "X-Guard-Category": verdict.category,
        "X-Guard-Layer": verdict.layer,
        "X-Guard-Reason": _ascii(verdict.reason, 120),
        # Who decided: the judge's model id, else the layer ("rules", "laya", "fallback").
        "X-Guard-Model": _ascii(verdict.model or verdict.layer, 120),
    }

    # The turn to save once the reply is done (the user id stays empty until login exists).
    turn = None
    if body.session_id:
        turn = chatlog.Turn(
            session_id=body.session_id,
            visitor_id=body.visitor_id,
            user_id=None,
            question=question,
            reply="",
            guard_category=verdict.category,
            guard_layer=verdict.layer,
            guard_reason=verdict.reason,
            ip_hash=chatlog.hash_ip(ip, settings.ip_hash_salt),
            user_agent=request.headers.get("user-agent"),
        )

    def save_later() -> BackgroundTask | None:
        return BackgroundTask(asyncio.to_thread, chatlog.save_turn, turn, settings) if turn else None

    if ready or not verdict.relevant:
        if retrieval:
            retrieval.cancel()
        reply = ready.reply if ready else guard.REPLIES[verdict.category]
        if turn:
            turn.reply = reply.strip()
            turn.provider = "quick" if ready else None
            turn.latency_ms = int((time.perf_counter() - started) * 1000)
        link_headers = (
            {"X-Reply-Link": ready.link_href, "X-Reply-Link-Label": _ascii(ready.link_label or "", 60)}
            if ready and ready.link_href
            else {}
        )
        return StreamingResponse(
            spoken(reply),
            media_type="text/plain; charset=utf-8",
            headers={"Cache-Control": "no-store", **guard_headers, **link_headers},
            background=save_later(),
        )

    assert retrieval is not None

    try:
        provider = get_chat_provider(settings)
    except ValueError as err:
        retrieval.cancel()
        log.error("chat: provider misconfigured: %s", err)
        return JSONResponse({"error": "The avatar isn't configured yet."}, status_code=503)

    found = await retrieval
    sources = [{"source": c.source, "score": round(c.score, 4)} for c in found]
    chunks = provider.stream(system_prompt(settings, context=rag.as_context(found)), turns)
    # Wait for the first chunk before answering, so a dead provider gets a proper error
    # status instead of an empty 200 stream.
    try:
        first = await anext(chunks)
    except StopAsyncIteration:
        first = ""
    except LLMError as err:
        log.error("chat: %s failed: %s", provider.model, err)
        return JSONResponse({"error": "The avatar can't think right now."}, status_code=502)

    # Known only now: which model actually answered (CHAT or CHAT_FALLBACK).
    fell_back = isinstance(provider, FallbackChat) and provider.fell_back
    served = getattr(provider, "served", provider)
    model_headers = {
        "X-LLM-Provider": served.name,
        "X-LLM-Model": provider.model,
        "X-LLM-Fallback": "1" if fell_back else "0",
        "X-RAG-Sources": _ascii(",".join(s["source"] for s in sources)),
    }

    async def body_stream():
        parts = [first]
        yield first
        try:
            async for text in chunks:
                parts.append(text)
                yield text
        except LLMError as err:  # mid-reply failure: end the text gracefully
            log.error("chat: %s failed mid-stream: %s", provider.model, err)
            parts.append(" …sorry, I lost my train of thought.")
            yield parts[-1]
        usage = provider.usage or {}
        latency = int((time.perf_counter() - started) * 1000)
        log.info(
            "chat reply: model=%s fallback=%s chunks=%d tokens_in=%s tokens_out=%s ms=%d",
            provider.model, fell_back, len(sources), usage.get("input_tokens"), usage.get("output_tokens"), latency,
        )
        if turn:
            turn.reply = "".join(parts).strip()
            turn.provider, turn.model, turn.fell_back = served.name, provider.model, fell_back
            turn.input_tokens, turn.output_tokens = usage.get("input_tokens"), usage.get("output_tokens")
            turn.latency_ms, turn.sources = latency, sources

    return StreamingResponse(
        body_stream(),
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no", **model_headers, **guard_headers},
        background=save_later(),
    )
