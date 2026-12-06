import json
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import auth, indexing, main
from app.config import settings
from app.routers import projects as projects_router

PUBLIC_PROJECTS = Path(__file__).resolve().parents[2] / "front-end" / "src" / "data" / "projects.json"


class MemoryStore:
    """auth.SessionStore in a dict, so tests never touch Supabase."""

    def __init__(self):
        self.users: dict[str, auth.User] = {}
        self.sessions: dict[str, tuple[str, auth.User]] = {}  # access hash -> (refresh hash, user)

    def upsert_user(self, identity):
        user = self.users.get(identity.sub) or auth.User(uuid.uuid4(), identity.email, identity.name, identity.picture)
        self.users[identity.sub] = user
        return user

    def create(self, user, access_hash, refresh_hash, user_agent):
        self.sessions[access_hash] = (refresh_hash, user)

    def by_access(self, access_hash):
        found = self.sessions.get(access_hash)
        return found[1] if found else None

    def rotate(self, refresh_hash, new_access_hash, new_refresh_hash):
        for access, (refresh, user) in list(self.sessions.items()):
            if refresh == refresh_hash:
                del self.sessions[access]
                self.sessions[new_access_hash] = (new_refresh_hash, user)
                return user
        return None

    def delete(self, refresh_hash):
        self.sessions = {a: (r, u) for a, (r, u) in self.sessions.items() if r != refresh_hash}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(auth, "store", MemoryStore())
    monkeypatch.setattr(settings, "google_client_id", "test-client.apps.googleusercontent.com")
    monkeypatch.setattr(settings, "project_details_allowed", "")
    monkeypatch.setattr(
        auth, "verify_google_token", lambda credential, client_id: auth.GoogleIdentity("sub-1", "Visitor@Example.com".lower(), "Visitor")
    )
    monkeypatch.setattr(projects_router, "load_details", lambda slug: {"longDescription": "The full story."} if slug == "nora" else None)
    return TestClient(main.app)


def sign_in(client) -> str:
    r = client.post("/api/v1/auth/login", json={"credential": "google-id-token-xyz"})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def test_sign_in_is_off_without_a_client_id(client, monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", "")
    assert client.get("/api/v1/auth/config").json() == {"google_client_id": None}
    assert client.post("/api/v1/auth/login", json={"credential": "google-id-token-xyz"}).status_code == 503


def test_login_returns_an_access_token_and_sets_the_refresh_cookie(client):
    r = client.post("/api/v1/auth/login", json={"credential": "google-id-token-xyz"})
    body = r.json()
    assert body["access_token"].startswith(auth.ACCESS_PREFIX)
    assert body["user"] == {"email": "visitor@example.com", "name": "Visitor", "picture": None, "authorised": True}
    cookie = r.headers["set-cookie"]
    assert auth.REFRESH_COOKIE in cookie and "HttpOnly" in cookie and "Path=/api" in cookie


def test_project_details_need_a_signed_in_authorised_user(client, monkeypatch):
    assert client.get("/api/v1/projects/nora").status_code == 401
    assert client.get("/api/v1/projects/nora", headers={"Authorization": "Bearer nonsense"}).status_code == 401
    token = sign_in(client)
    headers = {"Authorization": f"Bearer {token}"}
    r = client.get("/api/v1/projects/nora", headers=headers)
    assert r.status_code == 200 and r.json() == {"slug": "nora", "details": {"longDescription": "The full story."}}
    assert client.get("/api/v1/projects/unknown", headers=headers).status_code == 404
    assert client.get("/api/v1/projects/Bad_Slug", headers=headers).status_code == 422

    monkeypatch.setattr(settings, "project_details_allowed", "boss@example.com, @company.com")
    assert client.get("/api/v1/projects/nora", headers=headers).status_code == 403


def test_allow_list_accepts_emails_and_domains(monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", "id")
    monkeypatch.setattr(settings, "project_details_allowed", "boss@example.com, @company.com")
    user = lambda email: auth.User(uuid.uuid4(), email)  # noqa: E731
    assert auth.is_authorised(user("Boss@Example.com"))
    assert auth.is_authorised(user("anyone@company.com"))
    assert not auth.is_authorised(user("someone@else.com"))
    assert not auth.is_authorised(None)
    monkeypatch.setattr(settings, "google_client_id", "")
    assert not auth.is_authorised(user("boss@example.com"))  # sign-in off: nobody


def test_refresh_rotates_tokens_and_logout_ends_the_session(client):
    old = sign_in(client)
    r = client.post("/api/v1/auth/refresh")
    assert r.status_code == 200
    new = r.json()["access_token"]
    assert new != old
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {old}"}).status_code == 401
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {new}"}).json()["email"] == "visitor@example.com"

    assert client.post("/api/v1/auth/logout").status_code == 204
    assert client.post("/api/v1/auth/refresh").status_code == 401


def test_cookie_endpoints_reject_other_sites(client):
    sign_in(client)
    assert client.post("/api/v1/auth/refresh", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/v1/auth/refresh", headers={"Origin": "http://testserver"}).status_code == 200


def test_public_projects_json_has_no_private_fields():
    # The repo and the site bundle are public: case-study details must stay in Supabase.
    projects = json.loads(PUBLIC_PROJECTS.read_text(encoding="utf-8"))["projects"]
    leaked = {p["slug"]: sorted(set(p) & set(indexing.PRIVATE_PROJECT_FIELDS)) for p in projects}
    assert {s: f for s, f in leaked.items() if f} == {}


def test_index_merges_private_details_into_project_chunks(tmp_path):
    (tmp_path / "projects.json").write_text(
        json.dumps({"projects": [{"title": "NORA", "slug": "nora", "shortDescription": "Short.", "projectType": "Project", "status": "Development"}]}),
        encoding="utf-8",
    )
    chunk = indexing.build_chunks(tmp_path, {"nora": {"longDescription": "The full story."}})[0]
    assert "Description: The full story." in chunk.content
    assert "The full story." not in indexing.build_chunks(tmp_path)[0].content
