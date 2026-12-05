from typing import Literal

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """Read from environment variables (or back-end/.env locally). Names are case-insensitive."""

    cors_origins: list[str] = ["http://localhost:5173", "http://localhost:5000"]

    # ---- LLM ------------------------------------------------------------------
    # "offline":  no model, a canned reply (default, so the site works with no keys)
    # "openai":   any OpenAI-compatible chat API: Groq, OpenRouter, Together, DeepSeek,
    #             NVIDIA NIM, a local Ollama... set LLM_BASE_URL, LLM_API_KEY, LLM_MODEL
    # "anthropic": Claude through the official SDK; set ANTHROPIC_API_KEY (LLM_MODEL optional)
    llm_provider: Literal["offline", "openai", "anthropic"] = "offline"
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    anthropic_api_key: str = ""
    llm_max_tokens: int = 600

    # Who the avatar is (used in the system prompt until RAG supplies real context).
    persona_name: str = "Akhil Nadh"
    persona_title: str = "Gen AI Engineer"

    # Simple per-IP limits for /api/chat (per server instance).
    chat_per_minute: int = 10
    chat_per_day: int = 60

    # ---- GA4 insights (see app/routers/insights.py) ---------------------------
    ga_property_id: str = ""
    google_client_email: str = ""
    google_private_key: str = ""
    insights_since: str = "365daysAgo"

    model_config = {"env_file": ".env", "extra": "ignore"}


settings = Settings()
