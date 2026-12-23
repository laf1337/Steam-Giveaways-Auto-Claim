"""Раздачи, история, статистика и сканы."""

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Response
from redis.exceptions import RedisError

from app.api.deps import Protected, ServicesDep
from app.models import ClaimRequest, Giveaway, GiveawayPage, Kind, QueuedClaims, ScanList, Stats

router = APIRouter(tags=["giveaways"])
log = logging.getLogger(__name__)

Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]


@router.get("/giveaways", response_model=GiveawayPage)
def list_giveaways(
    services: ServicesDep,
    status: Literal["active", "ended"] | None = None,
    kind: Kind | None = None,
    limit: Limit = 20,
    offset: Offset = 0,
) -> Response:
    params = {"kind": kind, "limit": limit, "offset": offset}
    cacheable = status == "active"
    if cacheable:
        try:
            if body := services.cache.get_active(params):
                return Response(body, media_type="application/json")
        except RedisError as exc:  # без кэша ответ просто берётся из БД
            log.warning("Кэш недоступен: %s", type(exc).__name__)
            cacheable = False
    items, total = services.db.list_giveaways(status=status, **params)
    body = GiveawayPage(items=items, total=total).model_dump_json()
    if cacheable:
        services.cache.set_active(params, body)
    return Response(body, media_type="application/json")


@router.get("/giveaways/{giveaway_id}")
def get_giveaway(giveaway_id: int, services: ServicesDep) -> Giveaway:
    giveaway = services.db.get_giveaway(giveaway_id)
    if giveaway is None:
        raise HTTPException(404, "Раздача не найдена")
    return Giveaway(**giveaway)


@router.post("/giveaways/{giveaway_id}/claimed", dependencies=[Protected])
def mark_claimed(giveaway_id: int, services: ServicesDep) -> Giveaway:
    """Отметить раздачу забранной вручную. Повторный вызов не меняет время отметки."""
    if not services.db.mark_manual_claimed(giveaway_id):
        raise HTTPException(404, "Раздача не найдена")
    services.cache.invalidate_active()
    return get_giveaway(giveaway_id, services)


@router.post("/giveaways/{giveaway_id}/claim", status_code=202, dependencies=[Protected])
def claim_giveaway(
    giveaway_id: int,
    services: ServicesDep,
    background: BackgroundTasks,
    body: ClaimRequest | None = None,
    source: Literal["panel", "api"] = "api",
) -> QueuedClaims:
    """Забрать раздачу на указанные аккаунты; без списка - на все включённые, где её ещё нет."""
    if services.db.get_giveaway(giveaway_id) is None:
        raise HTTPException(404, "Раздача не найдена")
    account_ids = body.account_ids if body else None
    if account_ids and set(account_ids) - {account["id"] for account in services.db.list_accounts()}:
        raise HTTPException(404, "Аккаунт не найден")
    claim_ids = services.claims.request(giveaway_id, account_ids, source)
    background.add_task(services.notifier.refresh_buttons, giveaway_id)
    return QueuedClaims(claim_ids=claim_ids)


@router.get("/games/{app_id}/history")
def game_history(app_id: int, services: ServicesDep) -> GiveawayPage:
    items, total = services.db.list_giveaways(app_id=app_id)
    if not items:
        raise HTTPException(404, "Раздач этой игры не было")
    return GiveawayPage(items=items, total=total)


@router.get("/stats")
def stats(services: ServicesDep) -> Stats:
    return Stats(**services.db.stats())


@router.get("/scans", tags=["scans"])
def list_scans(services: ServicesDep, limit: Limit = 20) -> ScanList:
    return ScanList(items=services.db.list_scans(limit))


@router.post("/scans", status_code=202, tags=["scans"], dependencies=[Protected])
def request_scan(services: ServicesDep) -> dict[str, str]:
    services.cache.enqueue("scan")
    return {"status": "queued"}
