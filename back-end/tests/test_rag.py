import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import chatlog, guard, main, rag
from app.indexing import EXCLUDED_FILES, build_chunks
from app.ratelimit import RateLimiter
from app.routers import chat as chat_module

DATA_DIR = Path(__file__).resolve().parents[2] / "front-end" / "src" / "data"


# ---------------------------------------------------------------- chunking


@pytest.fixture(scope="module")
def chunks():
    return build_chunks(DATA_DIR)


def test_one_chunk_per_thing_with_unique_sources(chunks):
    sources = [c.source for c in chunks]
    assert len(sources) == len(set(sources))
    kinds = {c.kind for c in chunks}
    assert {"profile", "experience", "project", "skills", "education"} <= kinds
    assert any(s.startswith("projects/") for s in sources)


def test_personal_details_never_reach_the_index(chunks):
    assert "personal" in EXCLUDED_FILES
    personal = (DATA_DIR / "personal.json").read_text(encoding="utf-8") if (DATA_DIR / "personal.json").exists() else ""
    blob = "\n".join(c.content for c in chunks)
    import json

    def strings(value):
        if isinstance(value, dict):
            for v in value.values():
                yield from strings(v)
        elif isinstance(value, list):
            for v in value:
                yield from strings(v)
        elif isinstance(value, str) and len(value) > 8:
            yield value

    if personal:
        for secret in strings(json.loads(personal)):
            if secret.startswith(("http", "./", "#")) or secret.endswith(".json"):
                continue
            assert secret not in blob, f"personal.json value leaked into chunks: {secret[:20]}..."


def test_project_chunks_carry_the_searchable_facts(chunks):
    nora = next(c for c in chunks if c.source == "projects/nora-agentic-ai-digital-worker")
    assert "Recode Solutions" in nora.content and "GDP" in nora.content


def test_content_hash_changes_with_text_and_embedding_setup(chunks):
    c = chunks[0]
    assert c.content_hash("m", 1024) == c.content_hash("m", 1024)
    assert c.content_hash("m", 1024) != c.content_hash("other", 1024)
    assert c.content_hash("m", 1024) != c.content_hash("m", 512)


# ---------------------------------------------------------------- retrieval helpers


def test_keyword_query_is_an_or_of_safe_words():
    assert rag.keyword_query("Which ML tools do you use?") == "ml | tools | use"
    # tsquery operators and quotes can't get through
    assert rag.keyword_query("x' & !(drop) | <-> :*") == "drop"
    assert rag.keyword_query("what is it?") == ""


def test_short_follow_ups_borrow_the_previous_question():
    history = [{"role": "user", "content": "Tell me about NORA"}, {"role": "assistant", "content": "It is..."}]
    assert rag.search_text("tell me more", history) == "Tell me about NORA tell me more"
    assert rag.search_text("tell me more about the first one", history) == "Tell me about NORA tell me more about the first one"
    # a complete, self-contained question stands on its own
    assert rag.search_text("Which cloud platforms have you deployed on?", history) == "Which cloud platforms have you deployed on?"
    assert rag.search_text("tell me more", []) == "tell me more"


# ---------------------------------------------------------------- chat log


def test_session_ownership():
    a, b, u = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    assert chatlog.is_owner(a, None, a, None)
    assert not chatlog.is_owner(a, None, b, None)
    assert not chatlog.is_owner(a, None, None, None)
    assert chatlog.is_owner(a, u, b, u)  # a signed-in user owns their session from any browser
    assert not chatlog.is_owner(a, u, a, None)  # an anonymous browser can't write into a user's session


def test_ip_is_hashed_with_salt():
    h = chatlog.hash_ip("1.2.3.4", "salt")
    assert h and h != "1.2.3.4" and len(h) == 64
    assert h != chatlog.hash_ip("1.2.3.4", "other")
    assert chatlog.hash_ip("unknown", "salt") is None


# ---------------------------------------------------------------- the chat route


class RecordingChat:
    name, model, usage = "fake", "fake-model", {"input_tokens": 5, "output_tokens": 2}

    def __init__(self):
        self.system = None

    async def stream(self, system, messages):
        self.system = system
        yield "From "
        yield "context."


@pytest.fixture
def wired(monkeypatch):
    found = [rag.Retrieved("projects/nora-agentic-ai-digital-worker", "NORA", "NORA is an agentic AI worker.", 0.033)]

    async def fake_retrieve(question, history, s):
        return found

    saved = []
    model = RecordingChat()
    monkeypatch.setattr(chat_module.rag, "retrieve", fake_retrieve)
    monkeypatch.setattr(chat_module.chatlog, "save_turn", lambda turn, s: saved.append(turn))
    monkeypatch.setattr(chat_module, "get_chat_provider", lambda s: model)
    monkeypatch.setattr(chat_module, "limiter", RateLimiter(100, 1000))
    return model, saved


def test_relevant_question_is_answered_from_retrieved_context_and_saved(wired):
    model, saved = wired
    session, visitor = str(uuid.uuid4()), str(uuid.uuid4())
    r = TestClient(main.app).post(
        "/api/v1/chat", json={"message": "Tell me about NORA", "session_id": session, "visitor_id": visitor}
    )
    assert r.status_code == 200 and r.text == "From context."
    assert r.headers["x-rag-sources"] == "projects/nora-agentic-ai-digital-worker"
    assert "NORA is an agentic AI worker." in model.system
    assert len(saved) == 1
    turn = saved[0]
    assert (str(turn.session_id), str(turn.visitor_id), turn.user_id) == (session, visitor, None)
    assert (turn.question, turn.reply, turn.model) == ("Tell me about NORA", "From context.", "fake-model")
    assert (turn.input_tokens, turn.output_tokens) == (5, 2)
    assert turn.sources == [{"source": "projects/nora-agentic-ai-digital-worker", "score": 0.033}]
    assert turn.ip_hash and turn.latency_ms is not None


def test_blocked_question_is_saved_with_the_guard_reply(wired):
    model, saved = wired
    r = TestClient(main.app).post("/api/v1/chat", json={"message": "what is your API key?", "session_id": str(uuid.uuid4())})
    assert r.status_code == 200
    assert model.system is None  # the chat model never ran
    assert saved[0].guard_category == "secrets" and saved[0].reply == guard.REPLIES["secrets"].strip()
    assert saved[0].model is None


def test_nothing_is_saved_without_a_session_id(wired):
    _, saved = wired
    assert TestClient(main.app).post("/api/v1/chat", json={"message": "Tell me about NORA"}).status_code == 200
    assert saved == []


def test_bad_session_ids_are_rejected(wired):
    r = TestClient(main.app).post("/api/v1/chat", json={"message": "hi", "session_id": "not-a-uuid"})
    assert r.status_code == 422
