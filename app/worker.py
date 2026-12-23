"""Точка входа воркера: планировщик, очередь задач, опрос Telegram и watchdog ASF."""

import logging
import signal
import threading
from collections.abc import Callable

from app.api.deps import Services, build_services
from app.config import Settings, setup_logging
from app.scanner import Scanner, ScanSource
from app.sources.composite import build_source

ERROR_PAUSE_SECONDS = 5

log = logging.getLogger(__name__)


class Worker:
    def __init__(self, services: Services, source: ScanSource) -> None:
        self._services = services
        self._scanner = Scanner(services.settings, services.db, services.cache, source)
        self.stop = threading.Event()

    def run(self) -> None:
        self._services.db.recover_interrupted()
        loops = [self.scheduler_loop, self.queue_consumer_loop, self.asf_watchdog_loop]
        threads = [threading.Thread(target=loop, name=loop.__name__) for loop in loops]
        if self._services.notifier.enabled:
            # daemon: при остановке не ждём конца 30-секундного long-polling, offset уже сохранён
            threads.append(threading.Thread(target=self.telegram_poller_loop, name="telegram_poller_loop", daemon=True))
        for thread in threads:
            thread.start()
        self.stop.wait()
        log.info("Останавливаемся")
        for thread in threads:
            if not thread.daemon:
                thread.join()

    def scheduler_loop(self) -> None:
        interval = self._services.settings.scan_interval_minutes * 60
        delay = 0.0

        def first_delay() -> None:
            nonlocal delay
            age = self._services.db.seconds_since_last_ok_scan()
            delay = max(0.0, interval - age) if age is not None else 0.0

        self._guarded(first_delay)
        while not self.stop.wait(delay):
            ok = self._guarded(lambda: self._services.cache.enqueue("scan"))
            delay = interval if ok else 0.0

    def queue_consumer_loop(self) -> None:
        while not self.stop.is_set():
            self._guarded(self._consume_one)

    def telegram_poller_loop(self) -> None:
        while not self.stop.is_set():
            self._guarded(lambda: self._services.notifier.poll_once(self._services.claims))

    def asf_watchdog_loop(self) -> None:
        # Сначала пауза: сразу после старта стека ASF ещё подключает аккаунты
        while not self.stop.wait(self._services.settings.asf_watchdog_interval_seconds):
            self._guarded(self._services.claims.watch_accounts)

    def _guarded(self, step: Callable[[], None]) -> bool:
        """Поток не должен умереть из-за временного сбоя БД, Redis или сети."""
        try:
            step()
            return True
        except Exception:
            log.exception("Сбой в %s", threading.current_thread().name)
            self.stop.wait(ERROR_PAUSE_SECONDS)
            return False

    def _consume_one(self) -> None:
        task = self._services.cache.dequeue()
        if task:
            self.dispatch(task)

    def dispatch(self, task: str) -> None:
        kind, _, target = task.partition(":")
        if task == "scan":
            self._scanner.run()
        elif kind == "notify" and target.isdecimal():
            self._services.notifier.send_giveaway(int(target))
        elif kind == "claim" and target.isdecimal():
            self._services.claims.execute(int(target))
        else:
            log.warning("Неизвестная задача %r", task)


def main() -> None:
    setup_logging()
    settings = Settings()
    services = build_services(settings)
    services.db.open()
    worker = Worker(services, build_source(settings, services.cache))
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: worker.stop.set())
    try:
        worker.run()
    finally:
        services.close()


if __name__ == "__main__":
    main()
