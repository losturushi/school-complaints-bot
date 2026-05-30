from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# Абсолютный путь к .env рядом с этим пакетом (tg_botik/.env)
_ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    bot_token: SecretStr
    bot_username: str | None = None
    database_url: str
    proxy_url: str | None = None
    super_admin_id: int | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()