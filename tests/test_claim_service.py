import threading
import time

import pytest
from conftest import STATUSES, giveaway

from app.claim_service import ClaimService
from app.claimers.base import AccountLiveStatus, ClaimerError, ClaimResult
from app.scanner import Scanner
from app.worker import Worker


@pytest.fixture
def scan_and_work(services, source):
    """Скан и выполнение всей очереди тем же кодом, что и в воркере."""
    worker = Worker(services, source)

    def run(*items) -> None:
        source.items = list(items)
        worker.dispatch("scan")
        while task := services.cache.dequeue(timeout=1) if services.cache.redis.exists("queue:tasks") else None:
            worker.dispatch(task)

    return run


def statuses(db) -> dict[str, str]:
    return {claim["bot_name"]: claim["status"] for claim in db.list_claims()[0]}


def test_auto_account_claims_matching_giveaway(db, claimer, telegram, add_account, scan_and_work):
    add_account("main_acc")
    add_account("alt_acc")
    claimer.results["alt_acc"] = ClaimResult("already_owned")
    scan_and_work(giveaway(7, package_id=70))

    assert claimer.claimed == [("main_acc", 7, 70), ("alt_acc", 7, 70)]
    assert statuses(db) == {"main_acc": "claimed", "alt_acc": "already_owned"}
    main = next(claim for claim in db.list_claims()[0] if claim["bot_name"] == "main_acc")
    assert (main["attempts"], main["raw_response"], main["last_error"]) == (1, "OK", None)
    assert main["claimed_at"] is not None
    assert telegram.results == [("main_acc", "claimed"), ("alt_acc", "already_owned")]
    assert telegram.notified == [1]


def test_confirm_account_waits_for_explicit_confirmation(db, claims, claimer, add_account, scan_and_work, tasks):
    add_account("main_acc", "confirm")
    scan_and_work(giveaway(1))
    assert claimer.claimed == []
    assert statuses(db) == {"main_acc": "pending_confirm"}

    claims.confirm(1, "telegram")
    assert db.get_claim(1)["trigger_source"] == "telegram"
    assert tasks() == ["claim:1"]
    claims.execute(1)
    assert statuses(db) == {"main_acc": "claimed"}
    assert claims.confirm(1, "telegram") == []  # повторное нажатие ничего не делает
    assert tasks() == []


def test_off_mode_and_wrong_kind_are_ignored(db, claimer, add_account, scan_and_work):
    add_account("off_acc", "off")
    add_account("games_only")
    disabled = add_account("disabled")
    db.update_account(disabled["id"], enabled=False)
    scan_and_work(giveaway(1, kind="dlc"))
    assert db.list_claims() == ([], 0)
    assert claimer.claimed == []

    scan_and_work(giveaway(1, kind="dlc"), giveaway(2))
    assert statuses(db) == {"games_only": "claimed"}


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (ClaimResult("failed", error="bot_not_connected"), "bot_not_connected"),
        (ClaimerError("ASF недоступен"), "ASF недоступен"),
        (KeyError("неожиданно"), "KeyError"),
    ],
)
def test_failure_on_one_account_does_not_block_others(db, claimer, add_account, scan_and_work, failure, error):
    add_account("broken")
    add_account("healthy")
    claimer.results["broken"] = failure
    scan_and_work(giveaway(1))
    assert statuses(db) == {"broken": "failed", "healthy": "claimed"}
    assert next(c for c in db.list_claims()[0] if c["bot_name"] == "broken")["last_error"] == error

    # автоматически вторая попытка не делается
    scan_and_work(giveaway(1))
    assert len(claimer.claimed) == 2


def test_auto_claim_can_be_disabled_globally(settings, db, cache, source, claimer, telegram, add_account, tasks):
    add_account("main_acc")
    add_account("confirm_acc", "confirm")
    off = settings.model_copy(update={"auto_claim_enabled": False})
    source.items = [giveaway(1)]
    Scanner(off, db, cache, source).run()
    assert db.list_claims() == ([], 0)
    assert tasks() == ["notify:1"]

    # заявка, поставленная до выключения, тоже не выполняется, а ручной забор работает
    service = ClaimService(off, db, cache, claimer, telegram)
    Scanner(settings, db, cache, source).run()
    service.execute(1)
    assert claimer.claimed == []
    service.request(1, None, "panel")
    service.execute(1)
    assert claimer.claimed == [("main_acc", 1, 101)]


def test_failed_claim_is_retried_only_by_hand(db, claims, claimer, add_account, scan_and_work):
    add_account("main_acc")
    claimer.results["main_acc"] = ClaimResult("failed", error="RateLimitExceeded")
    scan_and_work(giveaway(1))
    claims.execute(1)
    assert claims.confirm(1, "telegram") == []  # кнопка Telegram подтверждает только ожидающие

    claimer.results.clear()
    assert claims.confirm(1, "panel", retry_failed=True)
    claims.execute(1)
    claim = db.get_claim(1)
    assert (claim["status"], claim["attempts"], claim["last_error"]) == ("claimed", 2, None)


def test_manual_request_skips_already_claimed_accounts(db, claims, add_account, scan_and_work, tasks):
    add_account("claimed_acc")
    add_account("off_acc", "off")
    explicit = add_account("disabled_acc", "off")
    db.update_account(explicit["id"], enabled=False)
    scan_and_work(giveaway(1))

    assert len(claims.request(1, None, "api")) == 1  # только off_acc
    assert statuses(db) == {"claimed_acc": "claimed", "off_acc": "queued"}
    assert len(claims.request(1, [explicit["id"]], "api")) == 1
    assert len(tasks()) == 2


def test_auto_claim_of_ended_giveaway_is_skipped(db, claims, claimer, scanner, source, add_account):
    add_account("main_acc")
    source.items = [giveaway(1)]
    scanner.run()
    source.items = []
    scanner.run()
    scanner.run()
    claims.execute(1)
    assert claimer.claimed == []
    assert db.get_claim(1)["status"] == "skipped"


def test_busy_lock_prevents_duplicate_claim(cache, claims, claimer, scanner, source, add_account):
    add_account("main_acc")
    source.items = [giveaway(1)]
    scanner.run()
    with cache.lock("claim:1", 120):
        claims.execute(1)
    assert claimer.claimed == []


def test_interrupted_claim_can_be_retried_after_restart(db, claims, scanner, source, add_account):
    add_account("main_acc")
    source.items = [giveaway(1)]
    scanner.run()
    assert db.start_claim(1)
    db.recover_interrupted()
    assert db.get_claim(1)["last_error"] == "interrupted"
    assert claims.confirm(1, "panel", retry_failed=True)


def test_account_sync_and_watchdog(db, claims, claimer, telegram, add_account):
    add_account("main_acc")
    add_account("lost_acc")
    disabled = add_account("disabled_acc")
    db.update_account(disabled["id"], enabled=False)
    claimer.bots = {
        "main_acc": AccountLiveStatus("needs_2fa", "TwoFactorAuthentication"),
        "disabled_acc": STATUSES["offline"],
    }
    synced = {account["bot_name"]: account for account in claims.sync_accounts()}
    assert (synced["main_acc"]["asf_status"], synced["main_acc"]["required_input"]) == (
        "needs_2fa",
        "TwoFactorAuthentication",
    )
    assert synced["lost_acc"]["asf_status"] == "error"

    claims.watch_accounts()
    assert telegram.alerts == [("main_acc", "needs_2fa"), ("lost_acc", "error")]  # выключенный не тревожит

    claimer.down = True
    claims.watch_accounts()
    assert {account["asf_status"] for account in db.list_accounts()} == {"error"}
    with pytest.raises(ClaimerError):
        claims.sync_accounts()


def test_unknown_task_is_ignored(services, source):
    Worker(services, source).dispatch("claim:abc")
    Worker(services, source).dispatch("что-то")


def test_worker_scans_on_start_and_stops_gracefully(services, db, cache, source, telegram, claimer, add_account):
    add_account("main_acc")
    source.items = [giveaway(1)]
    telegram.enabled = False  # без Telegram поток опроса не запускается
    worker = Worker(services, source)
    thread = threading.Thread(target=worker.run)
    thread.start()
    deadline = time.monotonic() + 10
    while not claimer.claimed and time.monotonic() < deadline:
        time.sleep(0.05)
    worker.stop.set()
    cache.enqueue("noop")  # разбудить BRPOP, чтобы тест не ждал его таймаут
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert claimer.claimed == [("main_acc", 1, 101)]
    assert statuses(db) == {"main_acc": "claimed"}  # текущая задача доведена до конца
