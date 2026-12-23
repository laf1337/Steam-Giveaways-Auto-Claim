"""Типы домена и Pydantic-схемы REST API."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, SecretStr, field_validator

Kind = Literal["game", "dlc", "other"]
ClaimMode = Literal["auto", "confirm", "off"]
ClaimStatus = Literal["pending_confirm", "queued", "claiming", "claimed", "already_owned", "skipped", "failed"]
TriggerSource = Literal["auto", "telegram", "panel", "api"]
AsfStatus = Literal["online", "offline", "needs_2fa", "needs_steam_guard", "needs_input", "error", "unknown"]
Language = Literal["en", "ru"]
InputType = Literal["TwoFactorAuthentication", "SteamGuard", "SteamParentalCode", "Login", "Password"]

BOT_NAME_PATTERN = r"^[A-Za-z0-9_-]{1,32}$"

DisplayName = Annotated[str, Field(min_length=1, max_length=100)]


class GiveawayClaim(BaseModel):
    id: int
    account_id: int
    bot_name: str
    display_name: str
    status: ClaimStatus
    claimed_at: datetime | None
    last_error: str | None


class Giveaway(BaseModel):
    id: int
    app_id: int
    package_id: int | None
    title: str
    kind: Kind
    url: str
    original_price: int | None
    currency: str | None
    started_at: datetime
    ends_at: datetime | None
    ended_at: datetime | None
    claimed: bool
    claims: list[GiveawayClaim]


class GiveawayPage(BaseModel):
    items: list[Giveaway]
    total: int


class Claim(BaseModel):
    id: int
    giveaway_id: int
    account_id: int
    app_id: int
    title: str
    kind: Kind
    url: str
    bot_name: str
    display_name: str
    status: ClaimStatus
    trigger_source: TriggerSource
    attempts: int
    last_error: str | None
    raw_response: str | None
    claimed_at: datetime | None
    giveaway_ended_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ClaimPage(BaseModel):
    items: list[Claim]
    total: int


class ClaimRequest(BaseModel):
    account_ids: list[int] | None = None


class QueuedClaims(BaseModel):
    claim_ids: list[int]


class Account(BaseModel):
    id: int
    bot_name: str
    display_name: str
    enabled: bool
    claim_mode: ClaimMode
    claim_kinds: list[Kind]
    asf_status: AsfStatus
    required_input: str | None
    last_status_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AccountList(BaseModel):
    items: list[Account]


class AccountCreate(BaseModel):
    bot_name: str = Field(pattern=BOT_NAME_PATTERN)
    display_name: DisplayName
    steam_login: str = Field(min_length=1, max_length=64)
    steam_password: SecretStr = Field(min_length=1, max_length=256)
    claim_mode: ClaimMode = "auto"
    claim_kinds: list[Kind] = ["game"]

    @field_validator("bot_name")
    @classmethod
    def _not_reserved(cls, value: str) -> str:
        if value.upper() == "ASF":
            raise ValueError("имя ASF зарезервировано")
        return value


class AccountPatch(BaseModel):
    display_name: DisplayName | None = None
    enabled: bool | None = None
    claim_mode: ClaimMode | None = None
    claim_kinds: list[Kind] | None = None


class PanelSettings(BaseModel):
    language: Language


class AccountInput(BaseModel):
    input_type: InputType
    value: SecretStr


class Scan(BaseModel):
    id: int
    started_at: datetime
    finished_at: datetime | None
    status: Literal["running", "ok", "failed"]
    found_count: int | None
    error: str | None


class ScanList(BaseModel):
    items: list[Scan]


class MonthCount(BaseModel):
    month: str
    count: int


class SavedAmount(BaseModel):
    currency: str
    amount: int  # в минимальных единицах валюты


class Stats(BaseModel):
    by_month: list[MonthCount]
    saved: list[SavedAmount]
    average_duration_hours: float | None
    claimed_copies: int


class Health(BaseModel):
    status: Literal["ok", "degraded"]
    db: Literal["ok", "error"]
    redis: Literal["ok", "error"]
    asf: Literal["ok", "error"]
