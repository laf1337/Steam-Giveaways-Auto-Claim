"""Подтверждение раздачи и данные об игре через Steam api/appdetails."""

from dataclasses import dataclass
from typing import Any

from app.sources.base import HttpFetcher, SourceError

URL = "https://store.steampowered.com/api/appdetails"


@dataclass(frozen=True)
class AppDetails:
    title: str
    kind: str
    package_id: int | None
    original_price: int | None
    currency: str | None


class SteamAppDetailsClient:
    def __init__(self, http: HttpFetcher, country_code: str) -> None:
        self._http = http
        self._country_code = country_code
        self._memo: dict[int, AppDetails | None] = {}

    def reset(self) -> None:
        """Мемоизация живёт один скан."""
        self._memo.clear()

    def confirm(self, app_id: int) -> AppDetails | None:
        """Данные об игре, если источник не ошибся и это временная раздача; иначе None.

        Вызывать только для позиций, которые источник пометил как активную раздачу.
        """
        if app_id not in self._memo:
            payload = self._http.get_json(URL, {"appids": app_id, "cc": self._country_code, "l": "english"})
            try:
                self._memo[app_id] = _parse(payload[str(app_id)])
            except (KeyError, TypeError, AttributeError) as exc:
                raise SourceError(f"appdetails {app_id}: неожиданный формат ответа") from exc
        return self._memo[app_id]


def _parse(entry: dict[str, Any]) -> AppDetails | None:
    if not entry["success"]:  # игра недоступна в этом регионе
        return None
    data = entry["data"]
    price = data.get("price_overview")
    free_subs = [
        sub
        for group in data.get("package_groups") or []
        for sub in group["subs"]
        if sub["price_in_cents_with_discount"] == 0
    ]
    # Во время раздачи Steam отдаёт is_free=true и final, равный полной цене,
    # поэтому надёжный признак - только discount_percent.
    discounted = bool(price) and price["discount_percent"] == 100 and price["initial"] > 0
    # «Free to keep» без price_overview; у обычных F2P is_free=true
    hidden_promo = not price and not data["is_free"] and bool(free_subs)
    if not (discounted or hidden_promo):
        return None

    package = max(
        free_subs,
        key=lambda sub: bool(sub.get("is_free_license")) or sub.get("percent_savings") == 100,
        default=None,
    )
    return AppDetails(
        title=data["name"],
        kind=data["type"] if data["type"] in ("game", "dlc") else "other",
        package_id=package["packageid"] if package else None,
        original_price=price["initial"] if price else None,
        currency=price["currency"] if price else None,
    )
