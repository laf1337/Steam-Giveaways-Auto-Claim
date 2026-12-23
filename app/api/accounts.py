"""Управление Steam-аккаунтами через ASF. Пароли и коды сразу уходят в ASF и нигде не сохраняются."""

from fastapi import APIRouter, HTTPException

from app.api.deps import Protected, ServicesDep
from app.claimers.base import ClaimerError
from app.db import Row
from app.models import Account, AccountCreate, AccountInput, AccountList, AccountPatch

router = APIRouter(prefix="/accounts", tags=["accounts"], dependencies=[Protected])


def _account_or_404(account_id: int, services: ServicesDep) -> Row:
    account = services.db.get_account(account_id)
    if account is None:
        raise HTTPException(404, "Аккаунт не найден")
    return account


def _bad_gateway(exc: ClaimerError) -> HTTPException:
    return HTTPException(502, str(exc))


@router.get("")
def list_accounts(services: ServicesDep) -> AccountList:
    return AccountList(items=services.db.list_accounts())


@router.post("", status_code=201)
def add_account(body: AccountCreate, services: ServicesDep) -> Account:
    # Сначала занимаем имя в БД: уникальный индекс не даст двум запросам перезаписать одного бота в ASF
    account = services.db.create_account(body.bot_name, body.display_name, body.claim_mode, body.claim_kinds)
    if account is None:
        raise HTTPException(409, "Аккаунт с таким bot_name уже есть")
    try:
        services.claimer.add_bot(body.bot_name, body.steam_login, body.steam_password.get_secret_value())
    except ClaimerError as exc:
        services.db.delete_account(account["id"])
        raise _bad_gateway(exc) from exc
    return Account(**account)


@router.post("/sync")
def sync_accounts(services: ServicesDep) -> AccountList:
    try:
        return AccountList(items=services.claims.sync_accounts())
    except ClaimerError as exc:
        raise _bad_gateway(exc) from exc


@router.patch("/{account_id}")
def update_account(account_id: int, body: AccountPatch, services: ServicesDep) -> Account:
    account = _account_or_404(account_id, services)
    if body.enabled is not None and body.enabled != account["enabled"]:
        switch = services.claimer.start_bot if body.enabled else services.claimer.stop_bot
        try:
            switch(account["bot_name"])
        except ClaimerError as exc:
            raise _bad_gateway(exc) from exc
    updated = services.db.update_account(account_id, **body.model_dump())
    if updated is None:
        raise HTTPException(404, "Аккаунт не найден")
    services.cache.invalidate_active()
    return Account(**updated)


@router.delete("/{account_id}", status_code=204)
def delete_account(account_id: int, services: ServicesDep) -> None:
    account = _account_or_404(account_id, services)
    try:
        services.claimer.delete_bot(account["bot_name"])
    except ClaimerError as exc:
        raise _bad_gateway(exc) from exc
    services.db.delete_account(account_id)
    services.cache.invalidate_active()


@router.post("/{account_id}/input")
def submit_input(account_id: int, body: AccountInput, services: ServicesDep) -> dict[str, str]:
    account = _account_or_404(account_id, services)
    try:
        services.claimer.submit_input(account["bot_name"], body.input_type, body.value.get_secret_value())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except ClaimerError as exc:
        raise _bad_gateway(exc) from exc
    return {"status": "sent"}
