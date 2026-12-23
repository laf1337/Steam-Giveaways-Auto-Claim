import httpx
import pytest
from conftest import appdetails_response, fetcher, load_fixture

from app.sources.base import SourceError
from app.sources.steam_appdetails import SteamAppDetailsClient
from app.sources.steam_store import SteamStoreSource


def make_source(handler, pauses=None) -> SteamStoreSource:
    http = fetcher(handler, pauses)
    return SteamStoreSource(http, SteamAppDetailsClient(http, "US"), "US")


def store(search):
    """Обработчик: search отвечает за выдачу, appdetails берётся из фикстуры."""

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["User-Agent"].startswith("steam-giveaway-monitor")
        if request.url.path == "/api/appdetails":
            return appdetails_response(request)
        assert request.url.path == "/search/results/"
        return search(request)

    return handler


def test_parses_fixture_and_keeps_only_real_giveaways():
    found = make_source(store(lambda _: httpx.Response(200, json=load_fixture("steam_search_page.json")))).fetch()

    # отсеяны: скидка 80%, F2P, бандл и пакет из нескольких игр
    assert [item.app_id for item in found] == [4680240, 5557680, 1000010]
    dlc, _, game = found
    # живой ответ Steam: is_free=true, final равен полной цене, но скидка 100%
    assert (dlc.kind, dlc.package_id, dlc.original_price, dlc.currency) == ("dlc", 1946142, 599, "USD")
    assert (game.kind, game.package_id, game.original_price, game.currency) == ("game", 777002, 1999, "USD")
    assert game.title == "Example Game"
    assert game.url == "https://store.steampowered.com/app/1000010/"
    assert game.ends_at is None


def test_search_package_id_is_used_when_appdetails_has_none():
    page = load_fixture("steam_search_page.json")
    page["results_html"] = page["results_html"].replace('"1000010" data-ds-packageid', '"1000040" data-ds-packageid')
    found = make_source(store(lambda _: httpx.Response(200, json=page))).fetch()
    assert (found[-1].app_id, found[-1].kind, found[-1].package_id) == (1000040, "other", 777001)


def test_pagination_requests_every_page():
    starts = []
    page = load_fixture("steam_search_page.json") | {"total_count": 120}

    def search(request):
        params = request.url.params
        starts.append(int(params["start"]))
        assert (params["specials"], params["maxprice"], params["count"], params["cc"]) == ("1", "free", "50", "US")
        return httpx.Response(200, json=page)

    found = make_source(store(search)).fetch()
    assert starts == [0, 50, 100]
    assert len(found) == 3  # повторы на страницах не дают дублей


def test_pagination_has_a_page_limit():
    starts = []
    page = load_fixture("steam_search_page.json") | {"total_count": 10**6}

    def search(request):
        starts.append(request.url.params["start"])
        return httpx.Response(200, json=page)

    make_source(store(search)).fetch()
    assert len(starts) == 20


def test_empty_result_is_not_an_error():
    empty = {"success": 1, "results_html": "", "total_count": 0, "start": 0}
    assert make_source(store(lambda _: httpx.Response(200, json=empty))).fetch() == []


def _timeout(request):
    raise httpx.ReadTimeout("timeout", request=request)


@pytest.mark.parametrize(
    "search",
    [
        lambda _: httpx.Response(403),
        lambda _: httpx.Response(500),
        _timeout,
        lambda _: httpx.Response(200, text="{broken"),
        lambda _: httpx.Response(200, json=[]),
        lambda _: httpx.Response(200, json={"total_count": 3}),
        lambda _: httpx.Response(200, json={"total_count": 3, "results_html": None}),
        lambda _: httpx.Response(200, json={"total_count": 3, "results_html": "<div>новая вёрстка</div>"}),
        lambda _: httpx.Response(
            200, json={"total_count": 1, "results_html": '<a class="search_result_row" data-ds-appid="1">x</a>'}
        ),
    ],
    ids=["403", "500", "timeout", "bad-json", "list", "no-html", "null-html", "no-rows", "no-discount-blocks"],
)
def test_failures_raise_source_error(search):
    with pytest.raises(SourceError):
        make_source(store(search)).fetch()


def test_temporary_errors_are_retried_with_growing_pauses():
    answers = [httpx.Response(429), httpx.Response(503)]
    empty = {"results_html": "", "total_count": 0}
    pauses = []
    source = make_source(store(lambda _: answers.pop(0) if answers else httpx.Response(200, json=empty)), pauses)
    assert source.fetch() == []
    assert [pause for pause in pauses if pause in (1, 2)] == [1, 2]


def test_requests_to_one_host_are_spaced():
    pauses = []
    page = load_fixture("steam_search_page.json")
    make_source(store(lambda _: httpx.Response(200, json=page)), pauses).fetch()
    # 1 поиск + 3 appdetails: перед каждым запросом, кроме первого, пауза до секунды
    assert len(pauses) == 3
    assert all(0.5 < pause <= 1.0 for pause in pauses)


def test_appdetails_rules_and_memo():
    calls = []

    def handler(request):
        calls.append(request.url.params["appids"])
        return appdetails_response(request)

    client = SteamAppDetailsClient(fetcher(handler), "US")
    promo = client.confirm(1000030)  # «Free to keep» без price_overview
    assert (promo.package_id, promo.original_price, promo.currency) == (888002, None, None)
    assert client.confirm(1000020) is None  # F2P
    assert client.confirm(1000050) is None  # недоступна в регионе
    client.confirm(1000030)
    assert calls == ["1000030", "1000020", "1000050"]
    client.reset()
    client.confirm(1000030)
    assert len(calls) == 4


@pytest.mark.parametrize("body", ["null", "[]", '{"1": {"success": true}}', '{"1": {"success": true, "data": []}}'])
def test_appdetails_unexpected_format(body):
    client = SteamAppDetailsClient(fetcher(lambda _: httpx.Response(200, text=body)), "US")
    with pytest.raises(SourceError):
        client.confirm(1)
