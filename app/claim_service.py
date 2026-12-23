"""Забор раздач: выполнение, подтверждение, пропуск, ручной запуск и статусы аккаунтов."""

import logging

from app.cache import Cache
from app.claimers.base import AccountLiveStatus, Claimer, ClaimerError, ClaimResult
from app.config import Settings
from app.db import Database, Row
from app.notifier import TelegramNotifier

CLAIM_LOCK_TTL = 2 * 60

log = logging.getLogger(__name__)


class ClaimService:
    def __init__(
        self, settings: Settings, db: Database, cache: Cache, claimer: Claimer, notifier: TelegramNotifier
    ) -> None:
        self._settings = settings
        self._db = db
        self._cache = cache
        self._claimer = claimer
        self._notifier = notifier

    def execute(self, claim_id: int) -> None:
        """Выполнить задачу claim:<id>. Дубли задач безопасны: работает только переход queued -> claiming."""
        with self._cache.lock(f"claim:{claim_id}", CLAIM_LOCK_TTL) as acquired:
            if not acquired:
                return
            claim = self._db.get_claim(claim_id)
            if claim is None or claim["status"] != "queued":
                return
            if claim["trigger_source"] == "auto":
                if not self._settings.auto_claim_enabled or not claim["account_enabled"]:
                    return
                if claim["giveaway_ended_at"]:
                    self._db.transition_claims("skipped", ["queued"], claim_id=claim_id, error="giveaway_ended")
                    self._cache.invalidate_active()
                    return
            if not self._db.start_claim(claim_id):
                return
            result = self._claim(claim)
            self._db.finish_claim(claim_id, result.status, result.error, result.raw_response)
            self._cache.invalidate_active()
        self._notifier.send_claim_result(claim, result)

    def _claim(self, claim: Row) -> ClaimResult:
        try:
            return self._claimer.claim(claim["bot_name"], claim["app_id"], claim["package_id"])
        except ClaimerError as exc:
            return ClaimResult("failed", error=str(exc))
        except Exception as exc:  # заявка не должна зависнуть в claiming из-за ошибки в клиенте
            log.exception("Неожиданная ошибка забора %s", claim["id"])
            return ClaimResult("failed", error=type(exc).__name__)

    def confirm(self, claim_id: int, trigger: str, *, retry_failed: bool = False) -> list[Row]:
        statuses = ["pending_confirm", "failed"] if retry_failed else ["pending_confirm"]
        return self._queue(self._db.transition_claims("queued", statuses, claim_id=claim_id, trigger=trigger))

    def confirm_all(self, giveaway_id: int, trigger: str) -> list[Row]:
        return self._queue(
            self._db.transition_claims("queued", ["pending_confirm"], giveaway_id=giveaway_id, trigger=trigger)
        )

    def skip(self, claim_id: int) -> list[Row]:
        return self._changed(self._db.transition_claims("skipped", ["pending_confirm"], claim_id=claim_id))

    def skip_all(self, giveaway_id: int) -> list[Row]:
        return self._changed(self._db.transition_claims("skipped", ["pending_confirm"], giveaway_id=giveaway_id))

    def request(self, giveaway_id: int, account_ids: list[int] | None, trigger: str) -> list[int]:
        """Ручной забор на указанные аккаунты, без списка - на все включённые."""
        claim_ids = self._db.request_claims(giveaway_id, account_ids or None, trigger)
        self._cache.invalidate_active()
        self._cache.enqueue(*(f"claim:{claim_id}" for claim_id in claim_ids))
        return claim_ids

    def _queue(self, rows: list[Row]) -> list[Row]:
        self._changed(rows)
        self._cache.enqueue(*(f"claim:{row['id']}" for row in rows))
        return rows

    def _changed(self, rows: list[Row]) -> list[Row]:
        if rows:
            self._cache.invalidate_active()
        return rows

    # --- статусы аккаунтов ---

    def sync_accounts(self) -> list[Row]:
        """Обновить статусы из ASF. Бросает ClaimerError, если ASF недоступен."""
        self._store_statuses(self._claimer.get_statuses())
        return self._db.list_accounts()

    def watch_accounts(self) -> None:
        """Проверка watchdog: обновить статусы и предупредить о проблемах."""
        try:
            accounts = self.sync_accounts()
        except ClaimerError as exc:
            log.warning("Watchdog: %s", exc)
            self._store_statuses({})
            accounts = self._db.list_accounts()
        for account in accounts:
            if account["enabled"]:
                self._notifier.alert_account(account)

    def _store_statuses(self, statuses: dict[str, AccountLiveStatus]) -> None:
        for account in self._db.list_accounts():
            # Бота нет в ASF (например, потерян volume) или сам ASF не отвечает
            live = statuses.get(account["bot_name"], AccountLiveStatus("error"))
            self._db.set_account_status(account["id"], live.asf_status, live.required_input)
