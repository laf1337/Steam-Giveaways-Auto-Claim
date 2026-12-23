"""Сборка сервисов и зависимости FastAPI."""

import hmac
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.security import APIKeyHeader

from app.cache import Cache
from app.claim_service import ClaimService
from app.claimers.asf import ASFClaimer
from app.claimers.base import Claimer
from app.config import Settings
from app.db import Database
from app.notifier import TelegramNotifier


@dataclass
class Services:
    settings: Settings
    db: Database
    cache: Cache
    claimer: Claimer
    notifier: TelegramNotifier
    claims: ClaimService

    def close(self) -> None:
        self.db.close()
        self.cache.close()


def build_services(settings: Settings) -> Services:
    db = Database(settings.database_url)
    cache = Cache.from_url(settings.redis_url)
    claimer = ASFClaimer(settings.asf_url, settings.asf_ipc_password)
    notifier = TelegramNotifier(settings, db, cache)
    return Services(settings, db, cache, claimer, notifier, ClaimService(settings, db, cache, claimer, notifier))


def get_services(request: Request) -> Services:
    return request.app.state.services


ServicesDep = Annotated[Services, Depends(get_services)]


def require_api_key(
    services: ServicesDep,
    key: Annotated[str | None, Depends(APIKeyHeader(name="X-API-Key", auto_error=False))],
) -> None:
    expected = services.settings.api_key
    if not expected or not key or not hmac.compare_digest(key.encode(), expected.encode()):
        raise HTTPException(401, "Неверный или отсутствующий X-API-Key")


Protected = Depends(require_api_key)
