"""LLM connectors. Each role in app/config.py (CHAT, CHAT_FALLBACK, GUARD, EVAL) becomes one
provider object built from its `Connector`:

  stream(system, messages)    the reply as text chunks (chat)
  classify(system, user, ..)  one small JSON object (the relevance judge, eval graders)
  usage                       token counts of the last call, when the API reports them

`FallbackChat` wraps CHAT and CHAT_FALLBACK: if CHAT errors or times out before its first
word, the same request goes to CHAT_FALLBACK. Adding a provider type is one class with
`stream` + `classify` plus a line in `build()`.
"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from typing import Protocol

import httpx

from app.config import Connector, Settings

log = logging.getLogger(__name__)

Message = dict[str, str]  # {"role": "user" | "assistant", "content": "..."}
Usage = dict[str, int]  # {"input_tokens": n, "output_tokens": n}

# Short connect / first-byte waits, so a provider that is down hands over to the fallback quickly.
STREAM_TIMEOUT = httpx.Timeout(30.0, connect=5.0)
CLASSIFY_TIMEOUT = httpx.Timeout(15.0, connect=5.0)


class LLMError(Exception):
    """The model could not be reached or refused the request."""


class Provider(Protocol):
    name: str
    model: str
    usage: Usage | None

    def stream(self, system: str, messages: list[Message]) -> AsyncIterator[str]: ...


def _first_json_object(text: str) -> dict:
    """Parse the first {...} in a model's reply (some models wrap JSON in prose or fences)."""
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise LLMError(f"no JSON in reply: {text[:120]!r}")
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError as err:
        raise LLMError(f"bad JSON in reply: {text[:120]!r}") from err
    if not isinstance(data, dict):
        raise LLMError("JSON reply is not an object")
    return data


def _usage(raw: dict | None) -> Usage | None:
    if not raw:
        return None
    return {"input_tokens": int(raw.get("prompt_tokens") or 0), "output_tokens": int(raw.get("completion_tokens") or 0)}


class OfflineProvider:
    """No model configured: answers with a fixed line, streamed like a real reply."""

    name = "offline"
    model = "none"
    usage: Usage | None = None
    reply = (
        "I'm not connected to my brain yet. Soon I'll answer from my projects, skills and "
        "experience. For now, scroll down to explore them."
    )

    async def stream(self, system: str, messages: list[Message]) -> AsyncIterator[str]:
        for word in self.reply.split(" "):
            await asyncio.sleep(0.03)
            yield word + " "


class OpenAICompatibleProvider:
    """Any API that speaks OpenAI's POST {base_url}/chat/completions
    (DeepSeek, NVIDIA NIM, Groq, OpenRouter, Together, Ollama, vLLM, ...)."""

    name = "openai"

    def __init__(self, c: Connector):
        if not c.base_url or not c.model:
            role = c.role.upper()
            raise ValueError(f"{role}_PROVIDER=openai needs {role}_BASE_URL and {role}_MODEL")
        self.url = f"{c.base_url.rstrip('/')}/chat/completions"
        self.headers = {"Authorization": f"Bearer {c.api_key}"} if c.api_key else {}
        self.model = c.model
        self.max_tokens = c.max_tokens
        self.extra_body = c.extra_body
        self.usage: Usage | None = None

    def _payload(self, messages: list[dict], **fields) -> dict:
        # extra_body last, so a model-specific option can override any default here.
        return {"model": self.model, "messages": messages, "max_tokens": self.max_tokens, **fields, **self.extra_body}

    async def stream(self, system: str, messages: list[Message]) -> AsyncIterator[str]:
        self.usage = None
        payload = self._payload(
            [{"role": "system", "content": system}, *messages],
            stream=True,
            stream_options={"include_usage": True},  # last chunk carries token counts
        )
        async with httpx.AsyncClient(timeout=STREAM_TIMEOUT) as client:
            try:
                async with client.stream("POST", self.url, json=payload, headers=self.headers) as res:
                    if res.status_code != 200:
                        body = (await res.aread()).decode(errors="replace")[:300]
                        raise LLMError(f"{self.model} {res.status_code}: {body}")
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
                        if usage := _usage(chunk.get("usage")):
                            self.usage = usage
                        choices = chunk.get("choices") or [{}]
                        text = (choices[0].get("delta") or {}).get("content")
                        if text:
                            yield text
            except httpx.HTTPError as err:
                raise LLMError(f"{self.model}: {err.__class__.__name__} {err}") from err

    async def classify(self, system: str, user: str, schema: dict) -> dict:
        self.usage = None
        payload = self._payload(
            [{"role": "system", "content": system}, {"role": "user", "content": user}],
            temperature=0,
            response_format={"type": "json_object"},
        )
        try:
            async with httpx.AsyncClient(timeout=CLASSIFY_TIMEOUT) as client:
                res = await client.post(self.url, json=payload, headers=self.headers)
        except httpx.HTTPError as err:
            raise LLMError(f"{self.model}: {err.__class__.__name__} {err}") from err
        if res.status_code != 200:
            raise LLMError(f"{self.model} {res.status_code}: {res.text[:300]}")
        try:
            body = res.json()
            content = body["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, ValueError) as err:
            raise LLMError("unexpected response shape") from err
        self.usage = _usage(body.get("usage"))
        return _first_json_object(content)


# Models that accept server-side refusal fallbacks (see the Claude API docs).
_FALLBACK_MODELS = {"claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5"}
# Defaults when <ROLE>_MODEL is empty for <ROLE>_PROVIDER=anthropic: small and fast for judging.
_ANTHROPIC_DEFAULTS = {"guard": "claude-haiku-5-5", "eval": "claude-haiku-5-5"}


class AnthropicProvider:
    """Claude through the official `anthropic` SDK."""

    name = "anthropic"

    def __init__(self, c: Connector):
        if not c.api_key:
            raise ValueError(f"{c.role.upper()}_PROVIDER=anthropic needs ANTHROPIC_API_KEY")
        import anthropic  # imported here so the other providers don't need the package loaded

        self._anthropic = anthropic
        self.client = anthropic.AsyncAnthropic(api_key=c.api_key)
        self.model = c.model or _ANTHROPIC_DEFAULTS.get(c.role, "claude-opus-5-5")
        self.max_tokens = c.max_tokens
        self.usage: Usage | None = None

    async def stream(self, system: str, messages: list[Message]) -> AsyncIterator[str]:
        self.usage = None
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
                final = await stream.get_final_message()
                self.usage = {"input_tokens": final.usage.input_tokens, "output_tokens": final.usage.output_tokens}
        except self._anthropic.APIError as err:
            raise LLMError(str(err)) from err

    async def classify(self, system: str, user: str, schema: dict) -> dict:
        self.usage = None
        try:
            response = await self.client.messages.create(
                model=self.model,
                max_tokens=max(self.max_tokens, 300),
                system=system,
                messages=[{"role": "user", "content": user}],
                # A fast, shallow call: no extended thinking, and the reply is forced to match `schema`.
                thinking={"type": "disabled"},
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
            )
        except self._anthropic.APIError as err:
            raise LLMError(str(err)) from err
        if response.stop_reason == "refusal":
            raise LLMError("classifier refused")
        self.usage = {"input_tokens": response.usage.input_tokens, "output_tokens": response.usage.output_tokens}
        text = next((b.text for b in response.content if b.type == "text"), "")
        return _first_json_object(text)


class FallbackChat:
    """CHAT first; if it fails before its first chunk (down, timeout, error status, empty
    reply), the same request goes to CHAT_FALLBACK. A failure halfway through a reply is not
    retried: the visitor has already seen part of it."""

    name = "fallback-chain"

    def __init__(self, primary: Provider, fallback: Provider):
        self.primary, self.fallback = primary, fallback
        self.served: Provider = primary
        self.fell_back = False

    @property
    def model(self) -> str:
        return self.served.model

    @property
    def usage(self) -> Usage | None:
        return self.served.usage

    async def stream(self, system: str, messages: list[Message]) -> AsyncIterator[str]:
        chunks = self.primary.stream(system, messages)
        try:
            first = await anext(chunks)
        except (LLMError, StopAsyncIteration) as err:
            log.warning("chat: %s failed before replying (%s); using fallback %s", self.primary.model, err or "empty reply", self.fallback.model)
            self.served, self.fell_back = self.fallback, True
            chunks = self.fallback.stream(system, messages)
            try:
                first = await anext(chunks)
            except StopAsyncIteration:
                return
        yield first
        async for text in chunks:
            yield text


def build(c: Connector) -> OpenAICompatibleProvider | AnthropicProvider:
    """A provider for an enabled connector. Raises ValueError when it's misconfigured."""
    if c.provider == "openai":
        return OpenAICompatibleProvider(c)
    if c.provider == "anthropic":
        return AnthropicProvider(c)
    raise ValueError(f"{c.role}: provider {c.provider!r} has no model")


def get_chat_provider(s: Settings) -> Provider:
    """CHAT, wrapped with CHAT_FALLBACK when one is configured."""
    chat = s.connector("chat")
    if not chat.enabled:
        return OfflineProvider()
    primary = build(chat)
    fallback = s.connector("chat_fallback")
    return FallbackChat(primary, build(fallback)) if fallback.enabled else primary


def get_guard_provider(s: Settings) -> OpenAICompatibleProvider | AnthropicProvider | None:
    """The relevance judge, or None (rules only)."""
    c = s.connector("guard")
    return build(c) if c.enabled else None


def get_eval_provider(s: Settings) -> OpenAICompatibleProvider | AnthropicProvider | None:
    """The grader for offline evals (RAGAS, guard eval). TODO: used by back-end/evals."""
    c = s.connector("eval")
    return build(c) if c.enabled else None
