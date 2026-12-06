"""Settings, read from environment variables (or back-end/.env locally; see .env.example).

Every model the back-end uses is a *connector* for one role, configured the same way:

    <ROLE>_PROVIDER      none | offline | openai | anthropic
    <ROLE>_BASE_URL      for "openai": any OpenAI-compatible API (DeepSeek, NVIDIA NIM, Groq,
                         OpenRouter, Together, a local Ollama...)
    <ROLE>_MODEL         the model id at that provider
    <ROLE>_API_KEY       optional: if empty, picked from the shared keys below by provider/host
    <ROLE>_MAX_TOKENS    reply length cap
    <ROLE>_EXTRA_BODY    optional JSON merged into every request, for model-specific options,
                         e.g. {"thinking": {"type": "disabled"}} for DeepSeek

Roles: CHAT (answers visitors), CHAT_FALLBACK (used when CHAT fails before replying),
GUARD (the relevance judge), EMBED (embeddings for RAG), EVAL (grader for RAGAS evals).
Swapping a model is a config change only.
"""

from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import urlparse

from pydantic_settings import BaseSettings

Provider = Literal["none", "offline", "openai", "anthropic"]
Role = Literal["chat", "chat_fallback", "guard", "embed", "eval"]


@dataclass(frozen=True)
class Connector:
    """One role's model, with its API key already resolved."""

    role: str
    provider: str
    base_url: str = ""
    api_key: str = ""
    model: str = ""
    max_tokens: int = 600
    extra_body: dict = field(default_factory=dict)

    @property
    def enabled(self) -> bool:
        return self.provider not in ("none", "offline")


class Settings(BaseSettings):
    cors_origins: list[str] = ["http://localhost:5173", "http://localhost:5000"]

    # Postgres (Supabase). Empty = no database; /api/v1/health reports "not configured".
    # A plain postgresql:// URL works; app/db.py switches it to the psycopg driver.
    # Special characters in the password must be URL-encoded (e.g. "@" -> %40).
    database_url: str = ""

    # ---- Shared API keys (a role's <ROLE>_API_KEY overrides) ------------------------
    deepseek_api_key: str = ""  # used for base URLs on deepseek.com
    nvidia_api_key: str = ""  # used for base URLs on nvidia.com
    anthropic_api_key: str = ""  # used for <ROLE>_PROVIDER=anthropic

    # ---- CHAT: answers the visitor (streamed) -----------------------------------------
    # "offline" = a fixed reply, so the site works with no keys at all.
    chat_provider: Provider = "offline"
    chat_base_url: str = ""
    chat_api_key: str = ""
    chat_model: str = ""
    chat_max_tokens: int = 600
    chat_extra_body: dict = {}

    # ---- CHAT_FALLBACK: takes over when CHAT errors or times out before replying ------
    chat_fallback_provider: Provider = "none"
    chat_fallback_base_url: str = ""
    chat_fallback_api_key: str = ""
    chat_fallback_model: str = ""
    chat_fallback_max_tokens: int = 600
    chat_fallback_extra_body: dict = {}

    # ---- GUARD: the relevance judge (app/guard.py), after the regex rules -------------
    guard_enabled: bool = True
    guard_provider: Provider = "none"  # "none" = rules only
    guard_base_url: str = ""
    guard_api_key: str = ""
    guard_model: str = ""
    guard_max_tokens: int = 200
    guard_extra_body: dict = {}

    # ---- GUARD layer 2: Laya (guard-service/), a fast relevance classifier ------------
    # It runs before (and alongside) the LLM judge: a confident answer decides on the spot,
    # anything in between goes to the judge. Empty LAYA_URL = skip Laya.
    laya_url: str = ""
    laya_api_key: str = ""
    laya_irrelevant_below: float = 0.04  # P(relevant) at or under this -> irrelevant
    laya_relevant_above: float = 0.5  # P(relevant) at or over this -> relevant
    laya_timeout: float = 3.0  # seconds; slower than this counts as "unsure"

    # ---- EMBED: embeddings for RAG (app/embeddings.py) --------------------------------
    embed_provider: Literal["none", "openai"] = "none"
    embed_base_url: str = ""
    embed_api_key: str = ""
    embed_model: str = ""
    embed_max_tokens: int = 0  # unused; keeps every role's settings the same shape
    embed_extra_body: dict = {}
    embed_dimensions: int | None = None  # shorten vectors (if the model supports it)
    embed_input_type: bool = False  # send input_type "query"/"passage" (NVIDIA retrieval models)

    # ---- EVAL: grader model for offline RAGAS evals (TODO: back-end/evals) ------------
    eval_provider: Provider = "none"
    eval_base_url: str = ""
    eval_api_key: str = ""
    eval_model: str = ""
    eval_max_tokens: int = 1000
    eval_extra_body: dict = {}

    # ---- RAG + chat log ------------------------------------------------------------
    rag_enabled: bool = True  # retrieve portfolio chunks for each relevant question
    rag_top_k: int = 5
    chat_log_enabled: bool = True  # save questions and replies to chat_messages
    ip_hash_salt: str = ""  # salt for hashing visitor IPs (set a random value in production)

    # Who the avatar is (used in the system prompt alongside the retrieved context).
    persona_name: str = "Akhil Nadh"
    persona_title: str = "Gen AI Engineer"

    # Simple per-IP limits for /api/v1/chat (per server instance).
    chat_per_minute: int = 10
    chat_per_day: int = 60

    # ---- Sign-in (Google) and gated project details (app/auth.py) --------------------
    # The OAuth client id from Google Cloud ("Web application"). Empty = sign-in is off: the
    # login popup shows a disabled button and nobody can open case-study details.
    google_client_id: str = ""
    # Who may read case-study details once signed in: comma-separated emails or "@domain"
    # entries. Empty = any signed-in Google account.
    project_details_allowed: str = ""
    session_cookie_secure: bool | None = None  # None = secure whenever the request is https
    session_cookie_samesite: Literal["lax", "strict", "none"] = "lax"

    # ---- GA4 insights (see app/routers/insights.py) ---------------------------------
    ga_property_id: str = ""
    google_client_email: str = ""
    google_private_key: str = ""
    insights_since: str = "365daysAgo"

    model_config = {"env_file": ".env", "extra": "ignore"}

    def resolve_api_key(self, provider: str, base_url: str, explicit: str = "") -> str:
        """The role's own key if set, else the shared key for that provider / host."""
        if explicit:
            return explicit
        if provider == "anthropic":
            return self.anthropic_api_key
        host = (urlparse(base_url).hostname or "").lower()
        if host == "deepseek.com" or host.endswith(".deepseek.com"):
            return self.deepseek_api_key
        if host == "nvidia.com" or host.endswith(".nvidia.com"):
            return self.nvidia_api_key
        return ""

    def connector(self, role: Role) -> Connector:
        get = lambda name: getattr(self, f"{role}_{name}")  # noqa: E731
        provider, base_url = get("provider"), get("base_url")
        return Connector(
            role=role,
            provider=provider,
            base_url=base_url,
            api_key=self.resolve_api_key(provider, base_url, get("api_key")),
            model=get("model"),
            max_tokens=get("max_tokens"),
            extra_body=dict(get("extra_body") or {}),
        )


settings = Settings()
