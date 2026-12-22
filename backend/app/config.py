"""Application configuration. Every integration is optional at startup."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./jobhunter.sqlite3"
    redis_url: str = "redis://localhost:6379/0"
    timezone: str = "Asia/Kolkata"

    secret_key: str = ""
    app_encryption_key: str = ""
    admin_password: str = ""

    # LLM router: providers are tried in LLM_ORDER; all use OpenAI-compatible chat endpoints and free tiers.
    llm_order: str = "groq,gemini,openrouter"
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    gemini_api_key: str = ""          # Google AI Studio key
    gemini_model: str = "gemini-2.5-flash"
    openrouter_api_key: str = ""
    openrouter_model: str = "meta-llama/llama-3.3-70b-instruct:free"

    serper_api_key: str = ""
    tavily_api_key: str = ""
    exa_api_key: str = ""
    x_bearer_token: str = ""
    reddit_client_id: str = ""
    reddit_client_secret: str = ""
    reddit_user_agent: str = "ai-job-hunter/0.1"
    hunter_api_key: str = ""

    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/api/v1/gmail/callback"

    auto_send_enabled: bool = False
    daily_send_limit: int = 8
    max_contacts_per_job: int = 2
    company_cooldown_days: int = 7

    embedding_backend: str = "auto"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"

    assets_dir: str = Field(default="../assets")
    cors_origins: str = "http://localhost:3000"

    @property
    def assets_path(self) -> Path:
        return Path(self.assets_dir).resolve()

    @property
    def resumes_original(self) -> Path:
        return self.assets_path / "resumes" / "original"

    @property
    def resumes_processed(self) -> Path:
        return self.assets_path / "resumes" / "processed"

    @property
    def resumes_generated(self) -> Path:
        return self.assets_path / "resumes" / "generated"

    @property
    def profile_path(self) -> Path:
        return self.assets_path / "profile" / "candidate_profile.json"


@lru_cache
def get_settings() -> Settings:
    return Settings()
