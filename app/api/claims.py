"""Заявки на забор: список, подтверждение, пропуск."""

from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query

from app.api.deps import Protected, ServicesDep
from app.db import Row
from app.models import Claim, ClaimPage, ClaimStatus

router = APIRouter(prefix="/claims", tags=["claims"], dependencies=[Protected])


@router.get("")
def list_claims(
    services: ServicesDep,
    status: ClaimStatus | None = None,
    account_id: int | None = None,
    giveaway_id: int | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ClaimPage:
    items, total = services.db.list_claims(
        status=status, account_id=account_id, giveaway_id=giveaway_id, limit=limit, offset=offset
    )
    return ClaimPage(items=items, total=total)


def _result(claim_id: int, changed: list[Row], services: ServicesDep, background: BackgroundTasks) -> Claim:
    claim = services.db.get_claim(claim_id)
    if claim is None:
        raise HTTPException(404, "Заявка не найдена")
    if not changed:
        raise HTTPException(409, f"Действие недоступно для статуса {claim['status']}")
    background.add_task(services.notifier.refresh_buttons, claim["giveaway_id"])
    return Claim(**claim)


@router.post("/{claim_id}/confirm", status_code=202)
def confirm_claim(
    claim_id: int, services: ServicesDep, background: BackgroundTasks, source: Literal["panel", "api"] = "api"
) -> Claim:
    """Подтвердить ожидающую заявку или повторить неудачную."""
    return _result(claim_id, services.claims.confirm(claim_id, source, retry_failed=True), services, background)


@router.post("/{claim_id}/skip")
def skip_claim(claim_id: int, services: ServicesDep, background: BackgroundTasks) -> Claim:
    return _result(claim_id, services.claims.skip(claim_id), services, background)
