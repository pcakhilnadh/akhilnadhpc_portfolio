import pytest
from fastapi.testclient import TestClient

from app import main
from app.config import settings
from app.llm import LLMError, OfflineProvider, OpenAICompatibleProvider
from app.ratelimit import RateLimiter
from app.routers import chat as chat_module
from app.routers import insights as insights_module


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "offline")
    monkeypatch.setattr(chat_module, "limiter", RateLimiter(100, 1000))
    return TestClient(main.app)


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_chat_streams_the_offline_reply(client):
    r = client.post("/api/chat", json={"message": "What projects have you built?"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    assert r.text.strip() == OfflineProvider.reply


def test_chat_rejects_empty_and_long_messages(client):
    assert client.post("/api/chat", json={"message": ""}).status_code == 422
    assert client.post("/api/chat", json={"message": "x" * 501}).status_code == 422


def test_chat_history_starts_with_a_user_turn_and_keeps_the_last_six():
    body = chat_module.ChatRequest(
        message="And now?",
        history=[{"role": "assistant", "content": "Hi!"}]
        + [{"role": r, "content": f"t{i}"} for i, r in enumerate(["user", "assistant"] * 4)],
    )
    turns = chat_module.conversation(body)
    assert turns[0]["role"] == "user"
    assert turns[-1] == {"role": "user", "content": "And now?"}
    assert len(turns) <= 7


def test_chat_rate_limit(client, monkeypatch):
    monkeypatch.setattr(chat_module, "limiter", RateLimiter(per_minute=2, per_day=10))
    assert client.post("/api/chat", json={"message": "a"}).status_code == 200
    assert client.post("/api/chat", json={"message": "b"}).status_code == 200
    assert client.post("/api/chat", json={"message": "c"}).status_code == 429


def test_chat_returns_502_when_the_model_fails_before_replying(client, monkeypatch):
    class Broken:
        name = "broken"
        model = "x"

        async def stream(self, system, messages):
            raise LLMError("down")
            yield ""  # makes this an async generator

    monkeypatch.setattr(chat_module, "get_provider", lambda s: Broken())
    assert client.post("/api/chat", json={"message": "hi"}).status_code == 502


def test_chat_returns_503_when_the_provider_is_misconfigured(client, monkeypatch):
    monkeypatch.setattr(settings, "llm_provider", "openai")
    monkeypatch.setattr(settings, "llm_base_url", "")
    assert client.post("/api/chat", json={"message": "hi"}).status_code == 503


def test_openai_compatible_provider_parses_the_sse_stream(monkeypatch):
    import httpx

    sse = (
        'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"Hello"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":" there"}}]}\n\n'
        "data: [DONE]\n\n"
    )
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        "app.llm.httpx.AsyncClient", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw)
    )
    provider = OpenAICompatibleProvider("https://llm.test/v1/", "k", "m", 100)

    async def collect():
        return "".join([t async for t in provider.stream("sys", [{"role": "user", "content": "hi"}])])

    import asyncio

    assert asyncio.run(collect()) == "Hello there"
    assert seen == {"url": "https://llm.test/v1/chat/completions", "auth": "Bearer k"}


def test_insights_not_configured(client, monkeypatch):
    monkeypatch.setattr(settings, "ga_property_id", "")
    r = client.get("/api/insights")
    assert r.status_code == 503
    assert r.headers["cache-control"] == "no-store"


def test_insights_shape(client, monkeypatch):
    monkeypatch.setattr(settings, "ga_property_id", "123")
    monkeypatch.setattr(settings, "google_client_email", "sa@x")
    monkeypatch.setattr(settings, "google_private_key", "key")
    monkeypatch.setattr(insights_module, "access_token", lambda e, k: "token")

    def row(dims, mets):
        return {"dimensionValues": [{"value": d} for d in dims], "metricValues": [{"value": str(m)} for m in mets]}

    async def fake_fetch(property_id, token, since):
        reports = [
            {"rows": [row([], [10, 7, 15, 40])]},
            {"rows": [row(["returning"], [3]), row(["new"], [7])]},
            {"rows": [row(["IN", "India"], [8]), row(["(not set)", "?"], [1])]},
            {"rows": [row(["Chennai", "India"], [5])]},
            {"rows": [row(["section_projects"], [12, 6]), row(["click_resume"], [4, 2])]},
        ]
        live = [{"rows": [row([], [2])]}, {"rows": [row(["US", "United States"], [1])]}, {"rows": []}]
        return reports, live

    monkeypatch.setattr(insights_module, "fetch_reports", fake_fetch)
    r = client.get("/api/insights")
    assert r.status_code == 200
    body = r.json()
    assert body["totals"] == {"users": 10, "newUsers": 7, "returningUsers": 3, "sessions": 15, "views": 40}
    assert body["countries"] == [{"code": "IN", "name": "India", "users": 8}]
    assert body["places"] == [{"city": "Chennai", "country": "India", "users": 5}]
    assert body["sections"] == [{"id": "projects", "views": 12, "users": 6}]
    assert body["clicks"] == [{"id": "resume", "count": 4}]
    assert body["live"]["users"] == 2
    assert "s-maxage=60" in r.headers["cache-control"]
