import logging
import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.config import settings
from app.versions import CURRENT, VERSIONS

# Our own INFO logs (e.g. "chat guard: off_topic via judge (...)") in the uvicorn console
# and in Vercel's function logs; uvicorn only sets up its own loggers.
logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(name)s: %(message)s")

app = FastAPI(title="Portfolio API", version=__version__)
# Only needed when the front-end calls the API from another origin; in production both
# are served from the same domain (vercel.json), and in dev Vite proxies /api.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

# Everything lives under /api/<version>/... (see app/versions.py).
for name, router in VERSIONS.items():
    app.include_router(router, prefix=f"/api/{name}")


@app.get("/api/version")
def version() -> dict[str, str | list[str] | None]:
    """What's deployed and which API versions it serves. Unversioned on purpose, so any
    client can read it; no database call."""
    commit = os.environ.get("VERCEL_GIT_COMMIT_SHA") or os.environ.get("GIT_COMMIT") or ""
    return {"version": __version__, "api": CURRENT, "apis": list(VERSIONS), "commit": commit[:7] or None}
