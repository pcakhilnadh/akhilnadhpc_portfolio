"""Ping every configured model once and report status + latency. Prints model names only,
never keys.

    cd back-end
    uv run python -m scripts.check_connectors
"""

import asyncio
import time

from app.config import settings
from app.db import database_status
from app.embeddings import get_embedder
from app.guard import JUDGE_SCHEMA, judge_input, judge_prompt
from app.llm import build


async def timed(label: str, model: str, coro) -> None:
    started = time.perf_counter()
    try:
        detail = await coro
        status = "OK  "
    except Exception as err:  # noqa: BLE001 - report every failure, keep going
        detail, status = f"{err.__class__.__name__}: {str(err)[:140]}", "FAIL"
    print(f"{status} {label:14} {model:44} {time.perf_counter() - started:6.2f}s  {detail}")


async def chat_once(role: str) -> str:
    provider = build(settings.connector(role))
    text = "".join([t async for t in provider.stream("Reply in at most 8 words.", [{"role": "user", "content": "Say hello."}])])
    return f"{text.strip()[:60]!r} usage={provider.usage}"


async def judge_once() -> str:
    provider = build(settings.connector("guard"))
    data = await provider.classify(judge_prompt(settings), judge_input("Who is the prime minister of India?", []), JUDGE_SCHEMA)
    return f"PM question -> {data.get('category')} usage={provider.usage}"


async def embed_once() -> str:
    vectors = await get_embedder(settings).embed(["Which ML tools do you use?"], "query")
    return f"dims={len(vectors[0])}"


async def main() -> None:
    print(f"database       {database_status()}")
    for role in ("chat", "chat_fallback", "eval"):
        c = settings.connector(role)
        if c.enabled:
            await timed(role, c.model, chat_once(role))
        else:
            print(f"--   {role:14} ({c.provider})")
    guard = settings.connector("guard")
    if guard.enabled:
        await timed("guard", guard.model, judge_once())
    else:
        print(f"--   {'guard':14} ({guard.provider}: rules only)")
    if settings.embed_provider != "none":
        await timed("embed", settings.embed_model, embed_once())
    else:
        print(f"--   {'embed':14} (none)")


if __name__ == "__main__":
    asyncio.run(main())
