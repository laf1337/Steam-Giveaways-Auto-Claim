from datetime import UTC, datetime

import httpx
import pytest
from conftest import appdetails_response, fetcher, giveaway, load_fixture

from app.config import Settings
from app.sources.base import Source, SourceError
from app.sources.composite import CompositeSource, build_source
from app.sources.gamerpower import GamerPowerSource
from app.sources.steam_appdetails import SteamAppDetailsClient

STEAM = "https://store.steampowered.com/app"
REDIRECTS = {
    "avatar-legends-the-fighting-game-tagah-character-pack-steam-dlc-giveaway": f"{STEAM}/5557680/Tagah/",
    "train-sim-world-7-metrolink-holiday-train-pack-steam-dlc-giveaway": f"{STEAM}/4680240/Metrolink/",
    "let-my-family-in-playtest-steam-key-giveaway": "https://www.alienwarearena.com/ucf/show/2176972",
    "promo-without-price": "https://short.example/promo",
    "gleam-key": "https://gleam.io/abc/key",
    "fanatical-key": "https://www.fanatical.com/en/game/x",
    "free-shooter": f"{STEAM}/1000020",
}


class Web:
    """Мок GamerPower, Steam appdetails и сторонних сайтов; считает обращения к редиректам."""

    def __init__(self, listing=None) -> None:
        self.listing = listing or httpx.Response(200, json=load_fixture("gamerpower_steam.json"))
        self.open_status = 301
        self.opened: list[tuple[str, str]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        if path == "/api/giveaways":
            assert request.url.params["platform"] == "steam"
            return self.listing
        if path == "/api/appdetails":
            return appdetails_response(request)
        if host == "www.gamerpower.com":
            self.opened.append((request.method, path))
            if request.method == "HEAD":  # живой GamerPower отвечает на HEAD 403
                return httpx.Response(403)
            return httpx.Response(self.open_status, headers={"location": REDIRECTS[path.removeprefix("/open/")]})
        if host == "short.example":
            return httpx.Response(302, headers={"location": f"{STEAM}/1000030/"})
        assert host != "store.steampowered.com", "страницу Steam открывать незачем"
        return httpx.Response(200)


def make_source(web, cache) -> GamerPowerSource:
    http = fetcher(web)
    return GamerPowerSource(http, SteamAppDetailsClient(http, "US"), cache)


def test_parses_fixture(cache):
    found = {item.app_id: item for item in make_source(Web(), cache).fetch()}

    # сторонние сайты, F2P и неактивная раздача пропущены
    assert set(found) == {5557680, 4680240, 1000030}
    dlc = found[5557680]
    assert (dlc.kind, dlc.package_id, dlc.original_price, dlc.currency) == ("dlc", 1999404, 699, "USD")
    assert dlc.ends_at == datetime(2026, 12, 27, 23, 59, tzinfo=UTC)
    assert dlc.url == f"{STEAM}/5557680/"
    promo = found[1000030]  # цены в Steam нет, берётся worth; ссылка идёт через два редиректа
    assert (promo.original_price, promo.currency, promo.package_id) == (499, "USD", 888002)


def test_redirects_are_cached(cache):
    web = Web()
    make_source(web, cache).fetch()
    assert cache.get_redirect(3903) == "5557680"
    assert cache.get_redirect(9002) == "external"
    assert 0 < cache.redis.ttl("cache:gp:redirect:3903") <= 7 * 24 * 3600

    web.opened.clear()
    assert len(make_source(web, cache).fetch()) == 3
    assert web.opened == []


def test_broken_external_site_is_skipped_but_not_cached(cache):
    class Broken(Web):
        def __call__(self, request):
            if request.url.host == "gleam.io":
                raise httpx.ConnectError("down", request=request)
            return super().__call__(request)

    assert len(make_source(Broken(), cache).fetch()) == 3
    assert cache.get_redirect(9002) is None


@pytest.mark.parametrize("end_date", ["N/A", "", None, "скоро"])
def test_unknown_end_date(cache, end_date):
    items = [load_fixture("gamerpower_steam.json")[0] | {"end_date": end_date}]
    assert make_source(Web(httpx.Response(200, json=items)), cache).fetch()[0].ends_at is None


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(201, json={"status": 0, "status_message": "No active giveaways available at the moment"}),
        httpx.Response(201),
        httpx.Response(200, json={"status": 201, "status_message": "No active giveaways available"}),
        httpx.Response(200, json=[]),
    ],
)
def test_no_active_giveaways_is_empty_result(cache, response):
    assert make_source(Web(response), cache).fetch() == []


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(403),
        httpx.Response(429),
        httpx.Response(500),
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json={"error": "?"}),
        httpx.Response(200, json=["строка"]),
        httpx.Response(200, json=[{"id": 1}]),
    ],
)
def test_failures_raise_source_error(cache, response):
    with pytest.raises(SourceError):
        make_source(Web(response), cache).fetch()


def test_network_failure_raises_source_error(cache):
    def offline(request):
        raise httpx.ConnectTimeout("timeout", request=request)

    with pytest.raises(SourceError):
        make_source(offline, cache).fetch()


def test_blocked_redirect_is_an_error_and_is_not_cached(cache):
    web = Web()
    web.open_status = 403
    with pytest.raises(SourceError):
        make_source(web, cache).fetch()
    assert cache.get_redirect(3903) is None


# --- CompositeSource ---


class Stub(Source):
    def __init__(self, name, items=(), error=None) -> None:
        self.name, self._items, self._error = name, items, error

    def fetch(self):
        if self._error:
            raise SourceError(self._error)
        return list(self._items)


ENDS = datetime(2027, 1, 1, tzinfo=UTC)


def test_composite_merges_without_duplicates():
    steam = Stub("steam_store", [giveaway(1, package_id=11, title="Steam title", original_price=None, currency=None)])
    extra = Stub(
        "gamerpower",
        [giveaway(1, package_id=99, title="GP title", original_price=499, ends_at=ENDS), giveaway(2, ends_at=ENDS)],
    )
    result = CompositeSource([steam, extra]).fetch_all()

    assert result.partial_errors == []
    first, second = result.items
    assert (first.app_id, first.package_id, first.title, first.ends_at) == (1, 11, "Steam title", ENDS)
    assert (first.original_price, first.currency) == (499, "USD")  # пустые поля дозаполнены
    assert second.app_id == 2


def test_composite_partial_failure():
    result = CompositeSource([Stub("steam_store", [giveaway(1)]), Stub("gamerpower", error="HTTP 500")]).fetch_all()
    assert [item.app_id for item in result.items] == [1]
    assert result.partial_errors == ["gamerpower: HTTP 500"]


def test_composite_all_failed():
    with pytest.raises(SourceError, match="steam_store: a; gamerpower: b"):
        CompositeSource([Stub("steam_store", error="a"), Stub("gamerpower", error="b")]).fetch_all()


def test_build_source_shares_appdetails_between_sources(cache):
    details_calls = []
    web = Web()

    def handler(request):
        if request.url.path == "/search/results/":
            return httpx.Response(200, json=load_fixture("steam_search_page.json"))
        if request.url.path == "/api/appdetails":
            details_calls.append(request.url.params["appids"])
        return web(request)

    settings = Settings(_env_file=None, sources_enabled="steam_store,gamerpower")
    result = build_source(settings, cache, fetcher(handler)).fetch_all()
    assert {item.app_id for item in result.items} == {4680240, 5557680, 1000010, 1000030}
    assert len(details_calls) == len(set(details_calls))
    assert next(i for i in result.items if i.app_id == 5557680).ends_at == datetime(2026, 12, 27, 23, 59, tzinfo=UTC)


def test_only_enabled_sources_are_used(cache):
    settings = Settings(_env_file=None, sources_enabled="gamerpower")
    result = build_source(settings, cache, fetcher(Web())).fetch_all()
    assert {item.app_id for item in result.items} == {5557680, 4680240, 1000030}
