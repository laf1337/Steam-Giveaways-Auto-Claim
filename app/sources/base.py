"""Контракт источников раздач и общий HTTP-клиент с паузами и повторами."""

import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import httpx

USER_AGENT = "steam-giveaway-monitor/2.0"
TIMEOUT_SECONDS = 15
HOST_PAUSE_SECONDS = 1.0
ATTEMPTS = 3


@dataclass(frozen=True)
class FoundGiveaway:
    app_id: int  # Steam AppID
    package_id: int | None  # Steam SubID бесплатного промо-пакета, если известен
    title: str
    url: str
    kind: str  # "game", "dlc" или "other"
    original_price: int | None  # в минимальных единицах (копейки/центы)
    currency: str | None  # ISO 4217
    ends_at: datetime | None  # UTC, если удалось определить


@dataclass(frozen=True)
class FetchResult:
    items: list[FoundGiveaway]
    partial_errors: list[str] = field(default_factory=list)


class SourceError(Exception):
    """Сетевая ошибка, 4xx/5xx, неожиданный формат ответа."""


class Source(ABC):
    name: str

    @abstractmethod
    def fetch(self) -> list[FoundGiveaway]:
        """Вернуть ВСЕ текущие временные 100% раздачи или бросить SourceError."""


def store_url(app_id: int) -> str:
    return f"https://store.steampowered.com/app/{app_id}/"


class HttpFetcher:
    def __init__(
        self, transport: httpx.BaseTransport | None = None, sleep: Callable[[float], None] = time.sleep
    ) -> None:
        self._client = httpx.Client(transport=transport, timeout=TIMEOUT_SECONDS, headers={"User-Agent": USER_AGENT})
        self._sleep = sleep
        self._last_request: dict[str, float] = {}

    def request(
        self, method: str, url: str, params: dict[str, Any] | None = None, *, read_body: bool = True
    ) -> httpx.Response:
        """Запрос без следования редиректам. Сеть, 429 и 5xx после всех попыток дают SourceError."""
        error = ""
        for attempt in range(ATTEMPTS):
            if attempt:
                self._sleep(2 ** (attempt - 1))
            try:
                request = self._client.build_request(method, url, params=params)
                self._throttle(request.url.host)
                response = self._client.send(request, stream=not read_body)
                response.close()
            except (httpx.HTTPError, httpx.InvalidURL) as exc:
                error = f"{type(exc).__name__}: {exc}"
                continue
            if response.status_code != 429 and response.status_code < 500:
                return response
            error = f"HTTP {response.status_code}"
        raise SourceError(f"{url}: {error}")

    def get_json(self, url: str, params: dict[str, Any] | None = None) -> Any:
        response = self.request("GET", url, params)
        if response.status_code != 200:
            raise SourceError(f"{url}: HTTP {response.status_code}")
        return parse_json(response)

    def _throttle(self, host: str) -> None:
        wait = self._last_request.get(host, float("-inf")) + HOST_PAUSE_SECONDS - time.monotonic()
        if wait > 0:
            self._sleep(wait)
        self._last_request[host] = time.monotonic()


def parse_json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError as exc:
        raise SourceError(f"{response.url}: ответ не является JSON") from exc
