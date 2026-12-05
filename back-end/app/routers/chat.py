"""POST /api/v1/chat: one visitor question in, the avatar's reply streamed back as plain text.

Every question first passes the relevance guard (app/guard.py). Off-topic, secret-seeking,
instruction-overriding or personal questions get a short in-character reply and never reach
the chat model.
"""

import asyncio
import logging
import time
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app import guard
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


@router.post("/chat")
async def chat(body: ChatRequest, request: Request):
    if not limiter.allow(client_ip(request)):
        return JSONResponse({"error": "Too many messages. Try again in a minute."}, status_code=429)

    turns = conversation(body)
    verdict = await guard.check(turns[-1]["content"], turns[:-1], settings)
    log.info("chat guard: %s via %s (%s)", verdict.category, verdict.layer, verdict.reason)
    guard_headers = {
        "X-Guard-Category": verdict.category,
        "X-Guard-Layer": verdict.layer,
        "X-Guard-Reason": verdict.reason.encode("ascii", "ignore").decode()[:120],
    }
    if not verdict.relevant:
        return StreamingResponse(
            spoken(guard.REPLIES[verdict.category]),
            media_type="text/plain; charset=utf-8",
            headers={"Cache-Control": "no-store", **guard_headers},
        )

    try:
        provider = get_chat_provider(settings)
    except ValueError as err:
        log.error("chat: provider misconfigured: %s", err)
        return JSONResponse({"error": "The avatar isn't configured yet."}, status_code=503)

    started = time.perf_counter()
    chunks = provider.stream(system_prompt(settings), turns)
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
    model_headers = {
        "X-LLM-Provider": getattr(provider, "served", provider).name,
        "X-LLM-Model": provider.model,
        "X-LLM-Fallback": "1" if fell_back else "0",
    }

    async def body_stream():
        yield first
        try:
            async for text in chunks:
                yield text
        except LLMError as err:  # mid-reply failure: end the text gracefully
            log.error("chat: %s failed mid-stream: %s", provider.model, err)
            yield " …sorry, I lost my train of thought."
        # TODO (chat log): save question, reply, guard verdict, model, usage and latency to
        # Supabase here, in the background (see the table sketch in app/db.py).
        usage = provider.usage or {}
        log.info(
            "chat reply: model=%s fallback=%s tokens_in=%s tokens_out=%s ms=%d",
            provider.model, fell_back, usage.get("input_tokens"), usage.get("output_tokens"),
            (time.perf_counter() - started) * 1000,
        )

    return StreamingResponse(
        body_stream(),
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no", **model_headers, **guard_headers},
    )
