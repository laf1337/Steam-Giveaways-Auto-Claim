"""Настройки сервиса из переменных окружения."""

import logging
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.models import Kind


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = Field("postgresql://postgres:change_me_pg@db:5432/steam_giveaways", repr=False)
    redis_url: str = Field("redis://redis:6379/0", repr=False)
    api_key: str = Field("", repr=False)

    telegram_token: str = Field("", repr=False)
    telegram_chat_id: str = ""
    panel_public_url: str = ""

    steam_country_code: str = Field("US", pattern="^[A-Za-z]{2}$")
    # NoDecode: значения приходят списком через запятую, а не JSON
    sources_enabled: Annotated[list[Literal["steam_store", "gamerpower"]], NoDecode] = Field(
        ["steam_store", "gamerpower"], min_length=1
    )
    scan_interval_minutes: int = Field(30, ge=1)
    notify_kinds: Annotated[list[Kind], NoDecode] = ["game"]

    auto_claim_enabled: bool = True
    asf_url: str = "http://asf:1242"
    asf_ipc_password: str = Field("", repr=False)
    asf_watchdog_interval_seconds: int = Field(60, ge=5)

    @field_validator("sources_enabled", "notify_kinds", mode="before")
    @classmethod
    def _split_commas(cls, value: object) -> object:
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value


def setup_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # httpx на уровне INFO пишет полный URL, а в URL Telegram лежит токен бота
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
