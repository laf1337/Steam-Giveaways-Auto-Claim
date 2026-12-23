"""Redis: очередь задач, блокировки, кэш, дедупликация алертов, offset Telegram."""

import hashlib
import json
from collections.abc import Iterator
from contextlib import contextmanager, suppress

import redis
from redis.exceptions import LockError

QUEUE = "queue:tasks"
ACTIVE_CACHE = "cache:giveaways:active:"
TG_OFFSET = "tg:updates:offset"

ACTIVE_CACHE_TTL = 60
REDIRECT_TTL = 7 * 24 * 3600
ALERT_TTL = 6 * 3600


class Cache:
    def __init__(self, client: redis.Redis) -> None:
        self.redis = client

    @classmethod
    def from_url(cls, url: str) -> "Cache":
        # socket_timeout должен быть больше таймаута BRPOP
        return cls(redis.Redis.from_url(url, decode_responses=True, socket_connect_timeout=3, socket_timeout=15))

    def close(self) -> None:
        self.redis.close()

    def ping(self) -> None:
        self.redis.ping()

    # --- очередь ---

    def enqueue(self, *tasks: str) -> None:
        if tasks:
            self.redis.lpush(QUEUE, *tasks)

    def dequeue(self, timeout: int = 5) -> str | None:
        item = self.redis.brpop([QUEUE], timeout=timeout)
        return item[1] if item else None

    # --- блокировки ---

    @contextmanager
    def lock(self, name: str, ttl: int) -> Iterator[bool]:
        """Неблокирующая блокировка: отдаёт False, если она уже занята."""
        lock = self.redis.lock(f"lock:{name}", timeout=ttl, blocking=False)
        acquired = lock.acquire()
        try:
            yield acquired
        finally:
            if acquired:
                with suppress(LockError):  # TTL мог истечь раньше
                    lock.release()

    # --- кэш GET /giveaways?status=active ---

    @staticmethod
    def _active_key(params: dict) -> str:
        return ACTIVE_CACHE + hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest()

    def get_active(self, params: dict) -> str | None:
        return self.redis.get(self._active_key(params))

    def set_active(self, params: dict, body: str) -> None:
        self.redis.set(self._active_key(params), body, ex=ACTIVE_CACHE_TTL)

    def invalidate_active(self) -> None:
        keys = list(self.redis.scan_iter(ACTIVE_CACHE + "*"))
        if keys:
            self.redis.delete(*keys)

    # --- редиректы GamerPower ---

    def get_redirect(self, giveaway_id: int) -> str | None:
        return self.redis.get(f"cache:gp:redirect:{giveaway_id}")

    def set_redirect(self, giveaway_id: int, target: str) -> None:
        self.redis.set(f"cache:gp:redirect:{giveaway_id}", target, ex=REDIRECT_TTL)

    # --- дедупликация алертов ASF ---

    def claim_alert(self, bot_name: str, status: str) -> bool:
        """True, если такой алерт ещё не отправляли за последние 6 часов."""
        return bool(self.redis.set(f"alert:asf:{bot_name}:{status}", "1", nx=True, ex=ALERT_TTL))

    def release_alert(self, bot_name: str, status: str) -> None:
        self.redis.delete(f"alert:asf:{bot_name}:{status}")

    # --- offset Telegram ---

    def get_tg_offset(self) -> int:
        return int(self.redis.get(TG_OFFSET) or 0)

    def set_tg_offset(self, offset: int) -> None:
        self.redis.set(TG_OFFSET, offset)
