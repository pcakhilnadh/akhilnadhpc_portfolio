"""LLM providers. Each one streams a reply as text chunks.

Pick one with LLM_PROVIDER (see app/config.py). Adding another is one class with
`async def stream(system, messages) -> AsyncIterator[str]` plus a line in `get_provider()`.
"""

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Protocol

import httpx

from app.config import Settings

Message = dict[str, str]  # {"role": "user" | "assistant", "content": "..."}

TIMEOUT = httpx.Timeout(60.0, connect=10.0)


class LLMError(Exception):
    """The model could not be reached or refused the request."""


class Provider(Protocol):
    name: str
    model: str

    def stream(self, system: str, messages: list[Message]) -> AsyncIterator[str]: ...


class OfflineProvider:
    """No model configured: answers with a fixed line, streamed like a real reply."""

    name = "offline"
    model = "none"
    reply = (
        "I'm not connected to my brain yet. Soon I'll answer from my projects, skills and "
        "experience. For now, scroll down to explore them."
    )

    async def stream(self, system: str, messages: list[Message]) -> AsyncIterator[str]:
        for word in self.reply.split(" "):
            await asyncio.sleep(0.03)
            yield word + " "


class OpenAICompatibleProvider:
    """Any API that speaks OpenAI's POST {base_url}/chat/completions with `stream: true`
    (Groq, OpenRouter, Together, DeepSeek, NVIDIA NIM, Ollama, vLLM, ...)."""

    name = "openai"

    def __init__(self, base_url: str, api_key: str, model: str, max_tokens: int):
        if not base_url or not model:
            raise ValueError("LLM_PROVIDER=openai needs LLM_BASE_URL and LLM_MODEL")
        self.url = f"{base_url.rstrip('/')}/chat/completions"
        self.api_key = api_key
        self.model = model
        self.max_tokens = max_tokens

    async def stream(self, system: str, messages: list[Message]) -> AsyncIterator[str]:
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, *messages],
            "max_tokens": self.max_tokens,
            "stream": True,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            try:
                async with client.stream("POST", self.url, json=payload, headers=headers) as res:
                    if res.status_code != 200:
                        body = (await res.aread()).decode(errors="replace")[:300]
                        raise LLMError(f"{res.status_code}: {body}")
                    async for line in res.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data)
                        except json.JSONDecodeError:
                            continue
                        choices = chunk.get("choices") or [{}]
                        text = (choices[0].get("delta") or {}).get("content")
                        if text:
                            yield text
            except httpx.HTTPError as err:
                raise LLMError(str(err)) from err


# Models that accept server-side refusal fallbacks (see the Claude API docs).
_FALLBACK_MODELS = {"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"}


class AnthropicProvider:
    """Claude through the official `anthropic` SDK."""

    name = "anthropic"

    def __init__(self, api_key: str, model: str, max_tokens: int):
        if not api_key:
            raise ValueError("LLM_PROVIDER=anthropic needs ANTHROPIC_API_KEY")
        import anthropic  # imported here so the other providers don't need the package loaded

        self._anthropic = anthropic
        self.client = anthropic.AsyncAnthropic(api_key=api_key)
        self.model = model or "claude-opus-5-5"
        self.max_tokens = max_tokens

    async def stream(self, system: str, messages: list[Message]) -> AsyncIterator[str]:
        extra: dict = {}
        if self.model in _FALLBACK_MODELS:
            # On a policy decline the API retries on a fallback model inside the same call.
            extra = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        try:
            async with self.client.beta.messages.stream(
                model=self.model,
                max_tokens=self.max_tokens,
                system=system,
                messages=messages,
                # Short conversational answers: low effort keeps replies quick and cheap.
                output_config={"effort": "low"},
                **extra,
            ) as stream:
                async for text in stream.text_stream:
                    yield text
        except self._anthropic.APIError as err:
            raise LLMError(str(err)) from err


def get_provider(s: Settings) -> Provider:
    if s.llm_provider == "openai":
        return OpenAICompatibleProvider(s.llm_base_url, s.llm_api_key, s.llm_model, s.llm_max_tokens)
    if s.llm_provider == "anthropic":
        return AnthropicProvider(s.anthropic_api_key, s.llm_model, s.llm_max_tokens)
    return OfflineProvider()
