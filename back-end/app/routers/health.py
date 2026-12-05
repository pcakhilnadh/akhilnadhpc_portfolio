"""GET /api/v1/health: is the API up, and can it reach the database?"""

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app import __version__
from app.config import settings
from app.db import database_status

router = APIRouter()


def models() -> dict[str, str]:
    """Which model each role uses (names only, never keys)."""
    out = {}
    for role in ("chat", "chat_fallback", "guard", "embed", "eval"):
        c = settings.connector(role)
        out[role] = c.model if c.enabled and c.model else c.provider
    return out


@router.get("/health", response_model=None)
def health() -> dict[str, str] | JSONResponse:
    """503 when a configured database is down; "not configured" is fine (it's optional)."""
    database = database_status()
    body = {
        "status": "unhealthy" if database == "disconnected" else "ok",
        "version": __version__,
        "models": models(),
        "database": database,
    }
    return JSONResponse(body, status_code=503) if database == "disconnected" else body
