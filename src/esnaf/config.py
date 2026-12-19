"""Ayarlar: ortam değişkenleri (ESNAF_ önekli) ve .env dosyası."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ESNAF_", env_file=".env", extra="ignore")

    env: Literal["dev", "test", "prod"] = "dev"
    log_level: str = "INFO"

    # Veritabanı: uygulama RLS'e tabi rolle bağlanır; göçler (migration) sahip rolle.
    database_url: str = "postgresql+psycopg://esnaf_app:esnaf_app@localhost:5432/esnaf"
    migration_database_url: str | None = None
    app_db_password: SecretStr | None = None  # göç sırasında esnaf_app rolüne verilir

    # LLM
    llm_backend: Literal["fake", "openai"] = "fake"
    llm_base_url: str = "http://localhost:8000/v1"
    llm_model: str = "esnaf"  # vLLM --lora-modules adı ya da birleştirilmiş model adı
    llm_api_key: SecretStr | None = None
    llm_guided_mode: Literal["guided_json", "structured_outputs", "none"] = "structured_outputs"
    llm_max_tokens: int = 512
    llm_temperature: float = 0.2
    llm_timeout_s: float = 60.0

    # ASR
    asr_backend: Literal["none", "faster_whisper"] = "none"
    asr_model_size: str = "small"

    # WhatsApp Cloud API
    whatsapp_verify_token: SecretStr = SecretStr("degistir-beni")
    whatsapp_app_secret: SecretStr = SecretStr("degistir-beni")
    whatsapp_access_token: SecretStr | None = None
    whatsapp_api_version: str = "v21.0"
    whatsapp_send: bool = False  # False ise giden mesajlar sadece loglanır (demo)

    # Hat
    history_limit: int = 20
    max_tool_steps: int = 4
    worker_poll_interval_s: float = 1.0
    max_job_attempts: int = 5


@lru_cache
def get_settings() -> Settings:
    return Settings()
