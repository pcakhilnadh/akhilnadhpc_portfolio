import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app import db, main
from app.routers import health
from app.config import settings


@pytest.mark.parametrize(
    "status, code, overall",
    [("connected", 200, "ok"), ("not configured", 200, "ok"), ("disconnected", 503, "unhealthy")],
)
def test_health_reports_the_database(monkeypatch, status, code, overall):
    monkeypatch.setattr(health, "database_status", lambda: status)
    r = TestClient(main.app).get("/api/v1/health")
    assert r.status_code == code
    assert r.json()["database"] == status
    assert r.json()["status"] == overall


def test_database_status_without_a_url(monkeypatch):
    monkeypatch.setattr(settings, "database_url", "")
    db.get_engine.cache_clear()
    try:
        assert db.database_status() == "not configured"
    finally:
        db.get_engine.cache_clear()


def test_database_status_connected_and_disconnected(monkeypatch):
    monkeypatch.setattr(db, "get_engine", lambda: create_engine("sqlite://"))
    assert db.database_status() == "connected"

    class Broken:
        def connect(self):
            from sqlalchemy.exc import OperationalError

            raise OperationalError("SELECT 1", {}, Exception("unreachable"))

    monkeypatch.setattr(db, "get_engine", lambda: Broken())
    assert db.database_status() == "disconnected"


def test_plain_postgres_urls_use_psycopg():
    assert db.normalize_url("postgresql://u:p@h:6543/db") == "postgresql+psycopg://u:p@h:6543/db"
    assert db.normalize_url("postgres://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    assert db.normalize_url("postgresql+psycopg://x") == "postgresql+psycopg://x"


def test_old_unversioned_paths_are_gone():
    client = TestClient(main.app)
    assert client.get("/health").status_code == 404
    assert client.post("/api/chat", json={"message": "hi"}).status_code == 404


def test_version_reports_the_deployed_build(monkeypatch):
    monkeypatch.setenv("VERCEL_GIT_COMMIT_SHA", "abcdef1234567890")
    r = TestClient(main.app).get("/api/version")
    assert r.status_code == 200
    assert r.json() == {"version": main.__version__, "api": "v1", "apis": ["v1"], "commit": "abcdef1"}


def test_version_without_a_known_commit(monkeypatch):
    monkeypatch.delenv("VERCEL_GIT_COMMIT_SHA", raising=False)
    monkeypatch.delenv("GIT_COMMIT", raising=False)
    assert TestClient(main.app).get("/api/version").json()["commit"] is None
