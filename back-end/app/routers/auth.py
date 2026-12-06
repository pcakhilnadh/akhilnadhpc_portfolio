"""/api/v1/auth/*: Google sign-in and sessions (see app/auth.py)."""

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from app import auth
from app.config import settings

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    credential: str = Field(min_length=10, max_length=5000)  # the Google ID token


@router.get("/config")
def config() -> dict:
    """What the login popup needs. A null client id means sign-in isn't switched on yet."""
    return {"google_client_id": settings.google_client_id or None}


@router.post("/login")
def login(body: LoginRequest, request: Request, response: Response) -> dict:
    if not settings.google_client_id:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Sign-in isn't available yet")
    identity = auth.verify_google_token(body.credential, settings.google_client_id)
    try:
        user = auth.store.upsert_user(identity)
    except RuntimeError as err:  # no database configured
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Sign-in isn't available") from err
    return auth.start_session(user, request, response)


@router.post("/refresh")
def refresh(request: Request, response: Response) -> dict:
    auth.check_same_origin(request)
    session = auth.refresh_session(request, response)
    if session is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")
    return session


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, response: Response) -> None:
    auth.check_same_origin(request)
    if token := request.cookies.get(auth.REFRESH_COOKIE):
        auth.store.delete(auth.token_hash(token))
    auth.clear_refresh_cookie(response)


@router.get("/me")
def me(user: auth.User = Depends(auth.current_user)) -> dict:
    return auth.user_json(user)
