"""API versions. Each version is one router, mounted at /api/<version> by `app.main`.

v1 is the whole API today. For a breaking change, add v2: build it from v1's routers and
swap in only the ones that change, mount both, and keep v1 until clients have moved.
Additive changes (new routes, new optional fields) stay in the current version.
"""

from fastapi import APIRouter

from app.routers import auth, chat, health, insights, projects

CURRENT = "v1"


def _version(*routers: APIRouter) -> APIRouter:
    version = APIRouter()
    for router in routers:
        version.include_router(router)
    return version


v1 = _version(health.router, chat.router, insights.router, auth.router, projects.router)

# Every version still served, oldest first.
VERSIONS: dict[str, APIRouter] = {"v1": v1}
