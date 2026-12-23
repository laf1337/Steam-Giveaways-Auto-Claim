"""Объединение источников: дедупликация по app_id и обработка частичных сбоев."""

import logging
from collections.abc import Sequence
from dataclasses import replace

from app.cache import Cache
from app.config import Settings
from app.sources.base import FetchResult, FoundGiveaway, HttpFetcher, Source, SourceError
from app.sources.gamerpower import GamerPowerSource
from app.sources.steam_appdetails import SteamAppDetailsClient
from app.sources.steam_store import SteamStoreSource

log = logging.getLogger(__name__)


class CompositeSource:
    def __init__(self, sources: Sequence[Source], details: SteamAppDetailsClient | None = None) -> None:
        """Источники идут по убыванию приоритета: данные первого не перезаписываются."""
        self._sources = sources
        self._details = details

    def fetch_all(self) -> FetchResult:
        if self._details:
            self._details.reset()
        merged: dict[int, FoundGiveaway] = {}
        errors: list[str] = []
        for source in self._sources:
            try:
                items = source.fetch()
            except SourceError as exc:
                log.warning("Источник %s недоступен: %s", source.name, exc)
                errors.append(f"{source.name}: {exc}")
                continue
            for item in items:
                known = merged.get(item.app_id)
                merged[item.app_id] = _fill_gaps(known, item) if known else item
        if len(errors) == len(self._sources):
            raise SourceError("; ".join(errors))
        return FetchResult(items=list(merged.values()), partial_errors=errors)


def _fill_gaps(primary: FoundGiveaway, extra: FoundGiveaway) -> FoundGiveaway:
    fields = ("package_id", "original_price", "currency", "ends_at")
    return replace(primary, **{name: getattr(extra, name) for name in fields if getattr(primary, name) is None})


def build_source(settings: Settings, cache: Cache, http: HttpFetcher | None = None) -> CompositeSource:
    http = http or HttpFetcher()
    details = SteamAppDetailsClient(http, settings.steam_country_code)
    sources: list[Source] = []
    if "steam_store" in settings.sources_enabled:
        sources.append(SteamStoreSource(http, details, settings.steam_country_code))
    if "gamerpower" in settings.sources_enabled:
        sources.append(GamerPowerSource(http, details, cache))
    return CompositeSource(sources, details)
