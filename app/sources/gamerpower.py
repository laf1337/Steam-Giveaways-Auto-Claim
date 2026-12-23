"""Дополнительный источник: GamerPower API (дата окончания и промо-раздачи без плашки -100%)."""

import logging
import re
from datetime import UTC, datetime
from urllib.parse import urljoin, urlsplit

from app.cache import Cache
from app.sources.base import FoundGiveaway, HttpFetcher, Source, SourceError, parse_json, store_url
from app.sources.steam_appdetails import SteamAppDetailsClient

URL = "https://www.gamerpower.com/api/giveaways"
STEAM_APP = re.compile(r"^https?://store\.steampowered\.com/app/(\d+)")
MAX_REDIRECTS = 5
EXTERNAL = "external"

log = logging.getLogger(__name__)


class GamerPowerSource(Source):
    name = "gamerpower"

    def __init__(self, http: HttpFetcher, details: SteamAppDetailsClient, cache: Cache) -> None:
        self._http = http
        self._details = details
        self._cache = cache

    def fetch(self) -> list[FoundGiveaway]:
        found = []
        for entry in self._list():
            try:
                if entry.get("status", "Active") != "Active":
                    continue
                gp_id, open_url = int(entry["id"]), str(entry["open_giveaway_url"])
            except (AttributeError, KeyError, TypeError, ValueError) as exc:
                raise SourceError("gamerpower: неожиданный формат раздачи") from exc

            app_id = self._resolve_cached(gp_id, open_url)
            details = self._details.confirm(app_id) if app_id else None
            if app_id is None or details is None:
                continue
            price, currency = details.original_price, details.currency
            if price is None:
                price, currency = _parse_worth(entry.get("worth"))
            found.append(
                FoundGiveaway(
                    app_id=app_id,
                    package_id=details.package_id,
                    title=details.title,
                    url=store_url(app_id),
                    kind=details.kind,
                    original_price=price,
                    currency=currency,
                    ends_at=_parse_end_date(entry.get("end_date")),
                )
            )
        return found

    def _list(self) -> list:
        response = self._http.request("GET", URL, {"platform": "steam"})
        if response.status_code == 201:  # так API сообщает, что активных раздач нет
            return []
        if response.status_code != 200:
            raise SourceError(f"gamerpower: HTTP {response.status_code}")
        payload = parse_json(response)
        if isinstance(payload, dict) and (
            payload.get("status") == 201 or "no active giveaways" in str(payload.get("status_message")).lower()
        ):
            return []
        if not isinstance(payload, list):
            raise SourceError("gamerpower: неожиданный формат ответа")
        return payload

    def _resolve_cached(self, gp_id: int, url: str) -> int | None:
        cached = self._cache.get_redirect(gp_id)
        if cached:
            return None if cached == EXTERNAL else int(cached)
        app_id, final = self._resolve(url)
        if final:
            self._cache.set_redirect(gp_id, str(app_id) if app_id else EXTERNAL)
        return app_id

    def _resolve(self, url: str) -> tuple[int | None, bool]:
        """Пройти по редиректам. Второе значение - можно ли запомнить ответ надолго."""
        for hop in range(MAX_REDIRECTS + 1):
            match = STEAM_APP.match(url)
            if match:
                return int(match[1]), True
            if hop == MAX_REDIRECTS:
                break
            try:
                location = self._next_hop(url)
            except SourceError as exc:
                if _is_gamerpower(url):
                    raise
                # Сломанный сторонний сайт - не сбой GamerPower: пропускаем и проверим в следующий раз
                log.info("Не удалось проверить внешнюю ссылку: %s", exc)
                return None, False
            if location is None:
                break
            url = urljoin(url, location)
        return None, True

    def _next_hop(self, url: str) -> str | None:
        response = self._http.request("HEAD", url, read_body=False)
        if response.status_code >= 400:  # HEAD поддерживают не все
            response = self._http.request("GET", url, read_body=False)
        if response.status_code in (401, 403) and _is_gamerpower(url):
            raise SourceError(f"{url}: HTTP {response.status_code}")
        return response.headers.get("location") if response.is_redirect else None


def _is_gamerpower(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    return host == "gamerpower.com" or host.endswith(".gamerpower.com")


def _parse_end_date(value: object) -> datetime | None:
    if not value or value == "N/A":
        return None
    try:
        return datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    except ValueError:
        log.warning("GamerPower: непонятная дата окончания %r", value)
        return None


def _parse_worth(value: object) -> tuple[int | None, str | None]:
    match = re.fullmatch(r"\$(\d+)(?:\.(\d{2}))?", str(value).strip())
    if not match:
        return None, None
    return int(match[1]) * 100 + int(match[2] or 0), "USD"
