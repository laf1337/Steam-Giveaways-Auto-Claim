"""GET /health."""

import logging
from collections.abc import Callable

from fastapi import APIRouter, Response

from app.api.deps import ServicesDep
from app.models import Health

router = APIRouter(tags=["health"])
log = logging.getLogger(__name__)


def _check(name: str, ping: Callable[[], None]) -> str:
    try:
        ping()
        return "ok"
    except Exception as exc:
        log.warning("Проверка %s не прошла: %s", name, type(exc).__name__)
        return "error"


@router.get("/health", responses={503: {"model": Health}})
def health(services: ServicesDep, response: Response) -> Health:
    db = _check("db", services.db.ping)
    redis = _check("redis", services.cache.ping)
    asf = _check("asf", services.claimer.ping)
    if "error" in (db, redis):
        response.status_code = 503
    return Health(status="ok" if db == redis == asf == "ok" else "degraded", db=db, redis=redis, asf=asf)
