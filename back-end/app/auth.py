"""Google sign-in and sessions, the same scheme as MyMoney.

  1. The browser gets a Google ID token from Google Identity Services and POSTs it to
     /api/v1/auth/login.
  2. We verify it with Google's keys (signature, audience = GOOGLE_CLIENT_ID, expiry, verified
     email), upsert the user, and start a session: a short-lived opaque access token (15 min)
     returned in the body, and a long-lived refresh token (30 days) in an httpOnly cookie.
     Only SHA-256 hashes of both are stored (auth_sessions).
  3. API calls send "Authorization: Bearer <access token>". When it expires the browser calls
     /api/v1/auth/refresh with the cookie and gets a new pair (the old refresh token stops
     working).

"Authorised" (may read case-study details) = signed in and, if PROJECT_DETAILS_ALLOWED is
set, listed there. Without GOOGLE_CLIENT_ID nobody can sign in, so nobody is authorised.
"""

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol
from urllib.parse import urlparse

from fastapi import Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import Settings, settings

ACCESS_PREFIX = "pf_access_"
REFRESH_PREFIX = "pf_refresh_"
ACCESS_TTL = timedelta(minutes=15)
REFRESH_TTL = timedelta(days=30)
REFRESH_COOKIE = "pf_refresh"

bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class GoogleIdentity:
    sub: str
    email: str
    name: str | None = None
    picture: str | None = None


@dataclass(frozen=True)
class User:
    id: uuid.UUID
    email: str
    name: str | None = None
    picture: str | None = None


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _now() -> datetime:
    return datetime.now(UTC)


# ---------------------------------------------------------------- storage

class SessionStore(Protocol):
    def upsert_user(self, identity: GoogleIdentity) -> User: ...
    def create(self, user: User, access_hash: str, refresh_hash: str, user_agent: str | None) -> None: ...
    def by_access(self, access_hash: str) -> User | None: ...
    def rotate(self, refresh_hash: str, new_access_hash: str, new_refresh_hash: str) -> User | None: ...
    def delete(self, refresh_hash: str) -> None: ...


class DbStore:
    """Sessions in Supabase (users + auth_sessions)."""

    def upsert_user(self, identity: GoogleIdentity) -> User:
        from sqlalchemy import select

        from app.db import session_scope
        from app.models import User as UserRow

        with session_scope() as db:
            row = db.scalar(
                select(UserRow).where(UserRow.auth_provider == "google", UserRow.auth_subject == identity.sub)
            )
            if row is None:
                row = UserRow(auth_provider="google", auth_subject=identity.sub)
                db.add(row)
            row.email, row.display_name, row.avatar_url = identity.email, identity.name, identity.picture
            row.last_seen_at = _now()
            db.flush()
            return User(row.id, identity.email, identity.name, identity.picture)

    def create(self, user: User, access_hash: str, refresh_hash: str, user_agent: str | None) -> None:
        from app.db import session_scope
        from app.models import AuthSession

        now = _now()
        with session_scope() as db:
            db.add(
                AuthSession(
                    user_id=user.id,
                    access_token_hash=access_hash,
                    refresh_token_hash=refresh_hash,
                    access_expires_at=now + ACCESS_TTL,
                    refresh_expires_at=now + REFRESH_TTL,
                    user_agent=(user_agent or "")[:500] or None,
                )
            )

    def _user(self, db, session) -> User | None:
        from app.models import User as UserRow

        row = db.get(UserRow, session.user_id)
        return User(row.id, row.email or "", row.display_name, row.avatar_url) if row else None

    def by_access(self, access_hash: str) -> User | None:
        from sqlalchemy import select

        from app.db import session_scope
        from app.models import AuthSession

        with session_scope() as db:
            session = db.scalar(select(AuthSession).where(AuthSession.access_token_hash == access_hash))
            if session is None or session.access_expires_at <= _now():
                return None
            return self._user(db, session)

    def rotate(self, refresh_hash: str, new_access_hash: str, new_refresh_hash: str) -> User | None:
        from sqlalchemy import select

        from app.db import session_scope
        from app.models import AuthSession

        now = _now()
        with session_scope() as db:
            session = db.scalar(select(AuthSession).where(AuthSession.refresh_token_hash == refresh_hash))
            if session is None or session.refresh_expires_at <= now:
                return None
            session.access_token_hash, session.refresh_token_hash = new_access_hash, new_refresh_hash
            session.access_expires_at, session.refresh_expires_at = now + ACCESS_TTL, now + REFRESH_TTL
            session.last_used_at = now
            return self._user(db, session)

    def delete(self, refresh_hash: str) -> None:
        from sqlalchemy import delete

        from app.db import session_scope
        from app.models import AuthSession

        with session_scope() as db:
            db.execute(delete(AuthSession).where(AuthSession.refresh_token_hash == refresh_hash))


store: SessionStore = DbStore()


# ---------------------------------------------------------------- Google

def verify_google_token(credential: str, client_id: str) -> GoogleIdentity:
    """Check the ID token's signature, audience and expiry with Google's public keys."""
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    try:
        claims = id_token.verify_oauth2_token(credential, google_requests.Request(), client_id)
    except ValueError as err:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid Google token") from err
    if not claims.get("email_verified"):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Email not verified")
    return GoogleIdentity(claims["sub"], claims["email"].lower(), claims.get("name"), claims.get("picture"))


# ---------------------------------------------------------------- sessions

def is_authorised(user: User | None, s: Settings = settings) -> bool:
    """May this user read case-study details?"""
    if user is None or not s.google_client_id:
        return False
    allowed = [a.strip().lower() for a in s.project_details_allowed.split(",") if a.strip()]
    if not allowed:
        return True
    email = user.email.lower()
    return any(email == a or (a.startswith("@") and email.endswith(a)) for a in allowed)


def user_json(user: User) -> dict:
    return {
        "email": user.email,
        "name": user.name,
        "picture": user.picture,
        "authorised": is_authorised(user),
    }


def _cookie_secure(request: Request) -> bool:
    if settings.session_cookie_samesite == "none":
        return True
    if settings.session_cookie_secure is not None:
        return settings.session_cookie_secure
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    return proto == "https"


def _set_refresh_cookie(response: Response, token: str, request: Request) -> None:
    response.set_cookie(
        REFRESH_COOKIE,
        token,
        max_age=int(REFRESH_TTL.total_seconds()),
        httponly=True,
        secure=_cookie_secure(request),
        samesite=settings.session_cookie_samesite,
        path="/api",
    )


def clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(REFRESH_COOKIE, path="/api")


def start_session(user: User, request: Request, response: Response) -> dict:
    access, refresh = ACCESS_PREFIX + secrets.token_urlsafe(32), REFRESH_PREFIX + secrets.token_urlsafe(32)
    store.create(user, token_hash(access), token_hash(refresh), request.headers.get("user-agent"))
    _set_refresh_cookie(response, refresh, request)
    return {"access_token": access, "expires_in": int(ACCESS_TTL.total_seconds()), "user": user_json(user)}


def refresh_session(request: Request, response: Response) -> dict | None:
    """A new token pair for the refresh cookie, or None (no cookie / expired / revoked)."""
    old = request.cookies.get(REFRESH_COOKIE)
    if not old:
        return None
    access, refresh = ACCESS_PREFIX + secrets.token_urlsafe(32), REFRESH_PREFIX + secrets.token_urlsafe(32)
    user = store.rotate(token_hash(old), token_hash(access), token_hash(refresh))
    if user is None:
        clear_refresh_cookie(response)
        return None
    _set_refresh_cookie(response, refresh, request)
    return {"access_token": access, "expires_in": int(ACCESS_TTL.total_seconds()), "user": user_json(user)}


def check_same_origin(request: Request) -> None:
    """Cookie-based endpoints (refresh, logout) only accept calls from this site."""
    origin = request.headers.get("origin")
    if not origin:
        return  # same-origin fetches may omit it; browsers always send it cross-site
    host = urlparse(origin).netloc
    ours = {request.headers.get("host"), request.headers.get("x-forwarded-host")}
    if host not in ours and origin not in settings.cors_origins:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Cross-site request")


# ---------------------------------------------------------------- dependencies

def current_user(creds: HTTPAuthorizationCredentials | None = Depends(bearer)) -> User:
    if creds is None or not creds.credentials.startswith(ACCESS_PREFIX):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in to continue")
    try:
        user = store.by_access(token_hash(creds.credentials))
    except RuntimeError as err:  # no database configured
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Sign-in isn't available") from err
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired")
    return user


def authorised_user(user: User = Depends(current_user)) -> User:
    if not is_authorised(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your account doesn't have access to case studies yet")
    return user
