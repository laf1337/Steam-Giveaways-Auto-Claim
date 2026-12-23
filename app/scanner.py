"""Сканирование: опрос источников, сохранение результата и постановка задач."""

import logging
from typing import Protocol

from app.cache import Cache
from app.config import Settings
from app.db import Database
from app.sources.base import FetchResult

SCAN_LOCK_TTL = 10 * 60

log = logging.getLogger(__name__)


class ScanSource(Protocol):
    def fetch_all(self) -> FetchResult: ...


class Scanner:
    def __init__(self, settings: Settings, db: Database, cache: Cache, source: ScanSource) -> None:
        self._settings = settings
        self._db = db
        self._cache = cache
        self._source = source

    def run(self) -> None:
        with self._cache.lock("scan", SCAN_LOCK_TTL) as acquired:
            if not acquired:
                log.info("Скан уже выполняется")
                return
            scan_id = self._db.start_scan()
            try:
                result = self._source.fetch_all()
                self._db.apply_scan(
                    result.items,
                    close_missing=not result.partial_errors,
                    auto_claim=self._settings.auto_claim_enabled,
                )
            except Exception as exc:  # SourceError или сбой транзакции: раздачи в обоих случаях не изменены
                log.exception("Скан %s не удался", scan_id)
                self._db.finish_scan(scan_id, "failed", None, str(exc) or type(exc).__name__)
                return
            error = f"partial: {'; '.join(result.partial_errors)}" if result.partial_errors else None
            self._db.finish_scan(scan_id, "ok", len(result.items), error)
            self._cache.invalidate_active()
            log.info("Скан %s: найдено %s", scan_id, len(result.items))

        self._cache.enqueue(
            *(f"claim:{claim_id}" for claim_id in self._db.queued_claim_ids()),
            *(f"notify:{gid}" for gid in self._db.unnotified_giveaway_ids(self._settings.notify_kinds)),
        )
