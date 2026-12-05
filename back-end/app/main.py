from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.routers import chat, insights

__version__ = "0.1.0"

app = FastAPI(title="Portfolio API", version=__version__)
# Only needed when the front-end calls the API from another origin; in production both
# are served from the same domain (vercel.json), and in dev Vite proxies /api.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

app.include_router(chat.router, prefix="/api")
app.include_router(insights.router, prefix="/api")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__, "llm": settings.llm_provider}
