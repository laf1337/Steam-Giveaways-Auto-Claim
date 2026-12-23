"""Основной источник: поиск Steam Store по скидкам с ценой 0."""

from collections.abc import Iterator

from bs4 import BeautifulSoup, Tag

from app.sources.base import FoundGiveaway, HttpFetcher, Source, SourceError, store_url
from app.sources.steam_appdetails import SteamAppDetailsClient

URL = "https://store.steampowered.com/search/results/"
PAGE_SIZE = 50
MAX_PAGES = 20


class SteamStoreSource(Source):
    name = "steam_store"

    def __init__(self, http: HttpFetcher, details: SteamAppDetailsClient, country_code: str) -> None:
        self._http = http
        self._details = details
        self._country_code = country_code

    def fetch(self) -> list[FoundGiveaway]:
        candidates: dict[int, int | None] = {}
        for row in self._rows():
            app_id = row.get("data-ds-appid", "")
            if app_id.isdecimal() and _is_full_discount(row):  # у наборов ID нет или их несколько
                package_id = row.get("data-ds-packageid", "")
                candidates.setdefault(int(app_id), int(package_id) if package_id.isdecimal() else None)

        found = []
        for app_id, package_id in candidates.items():
            details = self._details.confirm(app_id)
            if details:
                found.append(
                    FoundGiveaway(
                        app_id=app_id,
                        package_id=details.package_id or package_id,
                        title=details.title,
                        url=store_url(app_id),
                        kind=details.kind,
                        original_price=details.original_price,
                        currency=details.currency,
                        ends_at=None,
                    )
                )
        return found

    def _rows(self) -> Iterator[Tag]:
        for page in range(MAX_PAGES):
            start = page * PAGE_SIZE
            payload = self._http.get_json(
                URL,
                {
                    "query": "",
                    "start": start,
                    "count": PAGE_SIZE,
                    "specials": 1,
                    "maxprice": "free",
                    "infinite": 1,
                    "cc": self._country_code,
                    "l": "english",
                },
            )
            try:
                total, html = payload["total_count"], payload["results_html"]
                finished = start >= total
                rows = BeautifulSoup(html, "lxml").select("a.search_result_row")
            except (KeyError, TypeError) as exc:
                raise SourceError("steam search: неожиданный формат ответа") from exc
            if finished:
                return
            # Фильтр specials=1 всегда даёт блок скидки: его отсутствие означает смену вёрстки, а не «раздач нет»
            if not any(row.select_one(".discount_block") for row in rows):
                raise SourceError("steam search: не удалось разобрать разметку выдачи")
            yield from rows
            if start + PAGE_SIZE >= total:
                return


def _is_full_discount(row: Tag) -> bool:
    block = row.select_one(".discount_block")
    if block is None:
        return False
    percent = block.select_one(".discount_pct")
    original = block.select_one(".discount_original_price")
    is_free = block.get("data-discount") == "100" or (percent is not None and percent.get_text(strip=True) == "-100%")
    had_price = original is not None and any(char in "123456789" for char in original.get_text())
    return is_free and had_price
