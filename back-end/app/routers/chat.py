"""POST /api/chat: one visitor question in, the avatar's reply streamed back as plain text."""

import logging
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.config import settings
from app.llm import LLMError, get_provider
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


@router.post("/chat")
async def chat(body: ChatRequest, request: Request):
    if not limiter.allow(client_ip(request)):
        return JSONResponse({"error": "Too many messages. Try again in a minute."}, status_code=429)

    try:
        provider = get_provider(settings)
    except ValueError as err:
        log.error("chat: provider misconfigured: %s", err)
        return JSONResponse({"error": "The avatar isn't configured yet."}, status_code=503)

    chunks = provider.stream(system_prompt(settings), conversation(body))
    # Wait for the first chunk before answering, so a dead provider gets a proper error
    # status instead of an empty 200 stream.
    try:
        first = await anext(chunks)
    except StopAsyncIteration:
        first = ""
    except LLMError as err:
        log.error("chat: %s failed: %s", provider.name, err)
        return JSONResponse({"error": "The avatar can't think right now."}, status_code=502)

    async def body_stream():
        yield first
        try:
            async for text in chunks:
                yield text
        except LLMError as err:  # mid-reply failure: end the text gracefully
            log.error("chat: %s failed mid-stream: %s", provider.name, err)
            yield " …sorry, I lost my train of thought."

    return StreamingResponse(
        body_stream(),
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no", "X-LLM-Provider": provider.name},
    )
