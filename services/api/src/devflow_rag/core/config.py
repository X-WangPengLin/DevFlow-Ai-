from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    auth_mode: Literal["demo", "session"] = "demo"
    session_cookie_secure: bool = True
    session_ttl_seconds: int = Field(default=28800, ge=300, le=86400)
    database_url: str = "postgresql+psycopg://devflow:devflow_local@localhost:5433/devflow"
    cors_origins: str = "http://localhost:3000"
    ollama_url: str = "http://localhost:11434"
    embedding_model: str = "qwen3-embedding:4b"
    chat_model: str = "qwen3:8b"
    query_rewrite_enabled: bool = True
    query_rewrite_model: str = ""
    query_rewrite_timeout: float = Field(default=8, gt=0, le=30)
    query_rewrite_context_tokens: int = Field(default=2048, ge=1024, le=4096)
    query_rewrite_output_tokens: int = Field(default=160, ge=64, le=256)
    storage_dir: str = "../../data/uploads"
    max_upload_bytes: int = 10_000_000
    min_similarity: float = 0.35
    rerank_enabled: bool = True
    rerank_model: str = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
    rerank_revision: str = "1427fd652930e4ba29e8149678df786c240d8825"
    rerank_dir: str = ""
    rerank_python: str = ""
    rerank_max_candidates: int = Field(default=30, ge=1, le=30)
    rerank_batch_size: int = Field(default=8, ge=1, le=16)
    rerank_max_length: int = Field(default=256, ge=32, le=512)
    rerank_threads: int = Field(default=4, ge=1, le=8)
    rerank_timeout: float = Field(default=30, gt=0, le=120)
    rerank_allow_fallback: bool = True
    agent_max_steps: int = Field(default=20, ge=1, le=20)
    agent_max_retrievals: int = Field(default=3, ge=0, le=3)
    agent_max_tools: int = Field(default=8, ge=0, le=8)
    agent_max_chat_calls: int = Field(default=0, ge=0, le=2)
    agent_tool_max_attempts: int = Field(default=2, ge=1, le=3)
    agent_tool_timeout_seconds: float = Field(default=8, gt=0, le=30)
    agent_retry_delay_seconds: float = Field(default=0.15, ge=0, le=2)
    agent_model_context_tokens: int = Field(default=1024, ge=512, le=4096)
    agent_model_max_output_tokens: int = Field(default=128, ge=8, le=256)
    agent_model_input_budget: int = Field(default=2048, ge=0, le=8192)
    agent_model_output_budget: int = Field(default=256, ge=0, le=512)
    conversation_summary_threshold: int = Field(default=1600, ge=128, le=16000)
    conversation_recent_turns: int = Field(default=2, ge=1, le=5)
    conversation_context_tokens: int = Field(default=8192, ge=4096, le=16384)
    conversation_summary_timeout: float = Field(default=12, gt=0, le=30)
    diagnostic_session_max_phases: int = Field(default=4, ge=1, le=6)
    diagnostic_session_expiry_seconds: float = Field(default=3600, gt=0, le=86400)
    agent_timeout_seconds: float = Field(default=30, gt=0, le=120)

    model_config = SettingsConfigDict(env_file="../../.env", extra="ignore")

    @property
    def allowed_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
