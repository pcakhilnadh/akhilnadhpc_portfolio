import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main
from app.config import Settings, settings
from app.embeddings import Embedder, EmbeddingError, get_embedder
from app.llm import FallbackChat, LLMError, OpenAICompatibleProvider, get_chat_provider, get_guard_provider
from app.ratelimit import RateLimiter
from app.routers import chat as chat_module


def make_settings(**kw) -> Settings:
    """Settings that ignore back-end/.env."""
    return Settings(_env_file=None, **kw)


# ---------------------------------------------------------------- config / key resolution


def test_role_keys_come_from_the_shared_key_for_the_host():
    s = make_settings(
        deepseek_api_key="ds",
        nvidia_api_key="nv",
        anthropic_api_key="an",
        chat_provider="openai",
        chat_base_url="https://api.deepseek.com",
        chat_model="deepseek-flash",
        guard_provider="openai",
        guard_base_url="https://integrate.api.nvidia.com/v1",
        guard_model="small",
        eval_provider="anthropic",
    )
    assert s.connector("chat").api_key == "ds"
    assert s.connector("guard").api_key == "nv"
    assert s.connector("eval").api_key == "an"


def test_a_role_key_overrides_the_shared_key_and_unknown_hosts_get_none():
    s = make_settings(nvidia_api_key="nv", guard_base_url="https://integrate.api.nvidia.com/v1", guard_api_key="own")
    assert s.connector("guard").api_key == "own"
    assert make_settings(chat_base_url="http://localhost:11434/v1").connector("chat").api_key == ""
    # a look-alike host must not receive the NVIDIA key
    assert make_settings(nvidia_api_key="nv", chat_base_url="https://evil-nvidia.com.attacker.io").connector("chat").api_key == ""


def test_extra_body_is_parsed_from_json_env(monkeypatch):
    monkeypatch.setenv("CHAT_EXTRA_BODY", '{"thinking": {"type": "disabled"}}')
    assert make_settings().connector("chat").extra_body == {"thinking": {"type": "disabled"}}


def test_chat_is_wrapped_with_the_fallback_only_when_one_is_configured():
    base = dict(chat_provider="openai", chat_base_url="https://a.test/v1", chat_model="main")
    assert isinstance(get_chat_provider(make_settings(**base)), OpenAICompatibleProvider)
    chained = get_chat_provider(
        make_settings(**base, chat_fallback_provider="openai", chat_fallback_base_url="https://b.test/v1", chat_fallback_model="backup")
    )
    assert isinstance(chained, FallbackChat)
    assert (chained.primary.model, chained.fallback.model) == ("main", "backup")


def test_guard_is_off_when_its_provider_is_none():
    assert get_guard_provider(make_settings(guard_provider="none")) is None


# ---------------------------------------------------------------- fallback chain


class FakeChat:
    usage = None

    def __init__(self, model, chunks=None, fail_at=None):
        self.name, self.model, self.chunks, self.fail_at = "fake", model, chunks or [], fail_at

    async def stream(self, system, messages):
        for i, chunk in enumerate(self.chunks):
            if i == self.fail_at:
                raise LLMError(f"{self.model} broke")
            yield chunk
        if self.fail_at is not None and self.fail_at >= len(self.chunks):
            raise LLMError(f"{self.model} down")
        self.usage = {"input_tokens": 1, "output_tokens": len(self.chunks)}


def collect(provider):
    async def run():
        return "".join([c async for c in provider.stream("sys", [{"role": "user", "content": "hi"}])])

    return asyncio.run(run())


def test_primary_answers_when_it_works():
    chain = FallbackChat(FakeChat("deepseek", ["Hi", "!"]), FakeChat("nvidia", ["backup"]))
    assert collect(chain) == "Hi!"
    assert (chain.model, chain.fell_back, chain.usage["output_tokens"]) == ("deepseek", False, 2)


@pytest.mark.parametrize("primary", [FakeChat("deepseek", fail_at=0), FakeChat("deepseek", chunks=[])])
def test_fallback_takes_over_when_primary_fails_or_is_empty_before_replying(primary):
    chain = FallbackChat(primary, FakeChat("nvidia", ["From", " backup"]))
    assert collect(chain) == "From backup"
    assert (chain.model, chain.fell_back) == ("nvidia", True)


def test_no_fallback_once_the_primary_has_started_replying():
    chain = FallbackChat(FakeChat("deepseek", ["Hal", "f"], fail_at=1), FakeChat("nvidia", ["backup"]))
    with pytest.raises(LLMError):
        collect(chain)
    assert chain.fell_back is False


def test_both_down_raises():
    chain = FallbackChat(FakeChat("deepseek", fail_at=0), FakeChat("nvidia", fail_at=0))
    with pytest.raises(LLMError):
        collect(chain)


def test_chat_route_reports_the_fallback_model_in_headers(monkeypatch):
    chain = FallbackChat(FakeChat("deepseek", fail_at=0), FakeChat("nvidia-model", ["Backup answer"]))
    monkeypatch.setattr(chat_module, "get_chat_provider", lambda s: chain)
    monkeypatch.setattr(chat_module, "limiter", RateLimiter(100, 1000))
    r = TestClient(main.app).post("/api/v1/chat", json={"message": "Which ML tools do you use?"})
    assert r.status_code == 200
    assert r.text == "Backup answer"
    assert (r.headers["x-llm-model"], r.headers["x-llm-fallback"]) == ("nvidia-model", "1")


def test_chat_route_returns_502_when_both_models_are_down(monkeypatch):
    chain = FallbackChat(FakeChat("deepseek", fail_at=0), FakeChat("nvidia", fail_at=0))
    monkeypatch.setattr(chat_module, "get_chat_provider", lambda s: chain)
    monkeypatch.setattr(chat_module, "limiter", RateLimiter(100, 1000))
    assert TestClient(main.app).post("/api/v1/chat", json={"message": "Which ML tools do you use?"}).status_code == 502


# ---------------------------------------------------------------- embeddings


def embedder_with(handler, **kw):
    s = make_settings(
        embed_provider="openai", embed_base_url="https://integrate.api.nvidia.com/v1", embed_model="emb", nvidia_api_key="nv", **kw
    )
    return Embedder(s), handler


def test_embedder_request_shape_and_order(monkeypatch):
    seen = {}

    def handler(request):
        seen["url"], seen["auth"], seen["body"] = str(request.url), request.headers["authorization"], json.loads(request.content)
        # returned out of order on purpose: the client sorts by index
        return httpx.Response(200, json={"data": [{"index": 1, "embedding": [0.2]}, {"index": 0, "embedding": [0.1]}]})

    real = httpx.AsyncClient
    monkeypatch.setattr("app.embeddings.httpx.AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    embedder, _ = embedder_with(handler, embed_dimensions=1024, embed_input_type=True)
    vectors = asyncio.run(embedder.embed(["a", "b"], "passage"))
    assert vectors == [[0.1], [0.2]]
    assert seen["url"] == "https://integrate.api.nvidia.com/v1/embeddings"
    assert seen["auth"] == "Bearer nv"
    assert seen["body"]["dimensions"] == 1024 and seen["body"]["input_type"] == "passage"


def test_embedder_leaves_out_optional_fields_and_reports_errors(monkeypatch):
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(500, text="boom")

    real = httpx.AsyncClient
    monkeypatch.setattr("app.embeddings.httpx.AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    embedder, _ = embedder_with(handler)
    with pytest.raises(EmbeddingError):
        asyncio.run(embedder.embed(["a"], "query"))
    assert "dimensions" not in seen["body"] and "input_type" not in seen["body"]


def test_no_embedder_when_embed_is_off():
    assert get_embedder(make_settings(embed_provider="none")) is None


# ---------------------------------------------------------------- health


def test_health_lists_the_model_for_each_role(monkeypatch):
    monkeypatch.setattr(settings, "chat_provider", "openai")
    monkeypatch.setattr(settings, "chat_model", "deepseek-flash")
    monkeypatch.setattr(settings, "guard_provider", "openai")
    monkeypatch.setattr(settings, "guard_model", "judge-model")
    body = TestClient(main.app).get("/api/v1/health").json()
    assert body["models"] == {"chat": "deepseek-flash", "chat_fallback": "none", "guard": "judge-model", "embed": "none", "eval": "none"}
    assert "key" not in json.dumps(body).lower()
