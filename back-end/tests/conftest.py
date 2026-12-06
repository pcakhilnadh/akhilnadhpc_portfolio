import pytest

from app import guard, quick
from app.config import settings
from app.routers import health


@pytest.fixture(autouse=True)
def isolated_from_real_services(monkeypatch):
    """Tests never touch the real database or models configured in back-end/.env.
    Every role starts offline, with RAG and the chat log off; tests switch on what they need."""
    monkeypatch.setattr(health, "database_status", lambda: "not configured")
    monkeypatch.setattr(settings, "chat_provider", "offline")
    for role in ("chat_fallback", "guard", "embed", "eval"):
        monkeypatch.setattr(settings, f"{role}_provider", "none")
    monkeypatch.setattr(settings, "rag_enabled", False)
    monkeypatch.setattr(settings, "chat_log_enabled", False)
    monkeypatch.setattr(guard, "portfolio_names", lambda: ())
    monkeypatch.setattr(quick, "portfolio_facts", lambda: None)
    monkeypatch.setattr(settings, "laya_url", "")
    monkeypatch.setattr(settings, "google_client_id", "")  # sign-in off unless a test turns it on
