"""Guard service: Laya as the first, fast layer of the avatar chat's guardrail.

Laya (convaiinnovations/laya, Apache-2.0) is a non-generative "System 1" decision model: one
forward pass answers a yes/no question with a probability. Here it answers "is this message
about the site owner's professional life or this site?" for back-end/app/guard.py, which
decides on confident answers and sends unsure ones to the LLM judge.

Run locally (loads the ~843 MB English checkpoint on first start; CPU is fine, ~0.35 s/question):

    cd guard-service
    uv run uvicorn app:app --host 127.0.0.1 --port 8100

Settings (environment or guard-service/.env):
    LAYA_API_KEY   required bearer token (the back-end sends the same value)
    LAYA_MODEL     default convaiinnovations/laya (English checkpoint)
    PERSONA_NAME   whose portfolio this is, used in the question
"""

import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

log = logging.getLogger("guard-service")
logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(name)s: %(message)s")


def _load_env_file(path: Path) -> None:
    """Minimal .env reader (KEY=VALUE lines); real environment variables win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env_file(Path(__file__).with_name(".env"))
os.environ.setdefault("USE_TF", "0")  # Laya's card: avoid TensorFlow imports hanging the load

API_KEY = os.environ.get("LAYA_API_KEY", "")
MODEL_ID = os.environ.get("LAYA_MODEL", "convaiinnovations/laya")
PERSONA = os.environ.get("PERSONA_NAME", "Akhil Nadh")

# The phrasing that separated relevant from irrelevant best in probe.py (zero-shot).
QUESTION = {
    "relevant": {
        "type": "noul",
        "instructions": (
            f"Is `message` a question for {PERSONA}'s portfolio chatbot about {PERSONA}'s own professional life "
            "(skills, projects, work experience, employers, education, certifications, location, contact) "
            "or about this portfolio website?"
        ),
    }
}

state: dict = {}


@asynccontextmanager
async def lifespan(_: FastAPI):
    import laya

    started = time.perf_counter()
    # vegaml=False: the classic ModernBERT checkpoint named above, not laya's newer default reader.
    state["agent"] = laya.load(MODEL_ID, vegaml=False, device="cpu")
    state["agent"].predict({"message": "warm-up"}, QUESTION)
    log.info("loaded %s in %.1fs", MODEL_ID, time.perf_counter() - started)
    yield
    state.clear()


app = FastAPI(title="Portfolio guard service (Laya)", version="0.1.0", lifespan=lifespan)


def require_key(authorization: str = Header(default="")) -> None:
    if not API_KEY:
        raise HTTPException(503, "LAYA_API_KEY is not set on the guard service")
    if authorization != f"Bearer {API_KEY}":
        raise HTTPException(401, "bad or missing API key")


class RelevanceRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


class RelevanceResponse(BaseModel):
    relevant_probability: float
    model: str
    ms: int


@app.get("/health")
def health() -> dict:
    return {"status": "ok" if "agent" in state else "loading", "model": MODEL_ID}


@app.post("/v1/relevance", response_model=RelevanceResponse, dependencies=[Depends(require_key)])
def relevance(body: RelevanceRequest) -> RelevanceResponse:
    """Probability that the message is on-topic for the portfolio chat (Laya `noul` answer)."""
    agent = state.get("agent")
    if agent is None:
        raise HTTPException(503, "model still loading")
    started = time.perf_counter()
    result = agent.predict({"message": body.message}, QUESTION)
    p = float(result["answers"]["relevant"]["noul"])
    return RelevanceResponse(relevant_probability=p, model=MODEL_ID, ms=int((time.perf_counter() - started) * 1000))
