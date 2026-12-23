"""Фикстуры: настоящий PostgreSQL 16 (встроенный или TEST_DATABASE_URL), fakeredis и фейки внешних сервисов."""

import json
import os
from collections.abc import Callable, Iterator
from pathlib import Path

import fakeredis
import httpx
import pytest

from app.api.deps import Services
from app.cache import QUEUE, Cache
from app.claim_service import ClaimService
from app.claimers.base import AccountLiveStatus, Claimer, ClaimerError, ClaimResult
from app.config import Settings
from app.db import Database
from app.scanner import Scanner
from app.sources.base import FetchResult, FoundGiveaway, HttpFetcher, store_url

FIXTURES = Path(__file__).parent / "fixtures"
STATUSES = {"online": AccountLiveStatus("online"), "offline": AccountLiveStatus("offline")}


def load_fixture(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def giveaway(app_id: int = 1, **changes) -> FoundGiveaway:
    values = {
        "app_id": app_id,
        "package_id": 100 + app_id,
        "title": f"Game {app_id}",
        "url": store_url(app_id),
        "kind": "game",
        "original_price": 1999,
        "currency": "USD",
        "ends_at": None,
    }
    return FoundGiveaway(**(values | changes))


class FakeSource:
    """Источник для сканера: отдаёт заданный результат или бросает ошибку."""

    def __init__(self) -> None:
        self.items: list[FoundGiveaway] = []
        self.partial_errors: list[str] = []
        self.error: Exception | None = None

    def fetch_all(self) -> FetchResult:
        if self.error:
            raise self.error
        return FetchResult(list(self.items), list(self.partial_errors))


class FakeClaimer(Claimer):
    def __init__(self) -> None:
        self.bots: dict[str, AccountLiveStatus] = {}
        self.results: dict[str, ClaimResult | Exception] = {}
        self.claimed: list[tuple[str, int, int | None]] = []
        self.calls: list[tuple] = []
        self.down = False

    def _call(self, *call) -> None:
        if self.down:
            raise ClaimerError("ASF недоступен")
        self.calls.append(call)

    def ping(self) -> None:
        self._call("ping")

    def add_bot(self, bot_name: str, login: str, password: str) -> None:
        self._call("add_bot", bot_name, login, password)
        self.bots[bot_name] = STATUSES["offline"]

    def start_bot(self, bot_name: str) -> None:
        self._call("start_bot", bot_name)

    def stop_bot(self, bot_name: str) -> None:
        self._call("stop_bot", bot_name)

    def delete_bot(self, bot_name: str) -> None:
        self._call("delete_bot", bot_name)
        self.bots.pop(bot_name, None)

    def submit_input(self, bot_name: str, input_type: str, value: str) -> None:
        if " " in value:
            raise ValueError("пробел в коде")
        self._call("submit_input", bot_name, input_type, value)

    def get_statuses(self) -> dict[str, AccountLiveStatus]:
        self._call("get_statuses")
        return self.bots

    def claim(self, bot_name: str, app_id: int, package_id: int | None) -> ClaimResult:
        self.claimed.append((bot_name, app_id, package_id))
        result = self.results.get(bot_name, ClaimResult("claimed", raw_response="OK"))
        if isinstance(result, Exception):
            raise result
        return result


class FakeTelegram:
    enabled = True

    def __init__(self) -> None:
        self.results: list[tuple[str, str]] = []
        self.alerts: list[tuple[str, str]] = []
        self.refreshed: list[int] = []
        self.notified: list[int] = []

    def send_giveaway(self, giveaway_id: int) -> None:
        self.notified.append(giveaway_id)

    def send_claim_result(self, claim: dict, result: ClaimResult) -> None:
        self.results.append((claim["bot_name"], result.status))

    def alert_account(self, account: dict) -> None:
        self.alerts.append((account["bot_name"], account["asf_status"]))

    def refresh_buttons(self, giveaway_id: int) -> None:
        self.refreshed.append(giveaway_id)


@pytest.fixture(scope="session")
def database(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Database]:
    dsn, server = os.environ.get("TEST_DATABASE_URL"), None
    if not dsn:
        import pixeltable_pgserver

        server = pixeltable_pgserver.get_server(tmp_path_factory.mktemp("pg") / "data")
        dsn = server.get_uri()
    db = Database(dsn)
    db.open()
    db.init_db()
    db.init_db()  # схема идемпотентна
    yield db
    db.close()
    if server:
        server.cleanup()


@pytest.fixture
def db(database: Database) -> Database:
    with database.pool.connection() as conn:
        conn.execute(
            "TRUNCATE games, giveaways, steam_accounts, giveaway_claims, scans, app_settings RESTART IDENTITY CASCADE"
        )
    return database


@pytest.fixture
def cache() -> Cache:
    return Cache(fakeredis.FakeRedis(decode_responses=True))


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        api_key="test-key",
        telegram_token="123:TOKEN",
        telegram_chat_id="42",
        panel_public_url="https://steam.example.com/panel",
        notify_kinds="game",
    )


@pytest.fixture
def source() -> FakeSource:
    return FakeSource()


@pytest.fixture
def claimer() -> FakeClaimer:
    return FakeClaimer()


@pytest.fixture
def telegram() -> FakeTelegram:
    return FakeTelegram()


@pytest.fixture
def claims(settings, db, cache, claimer, telegram) -> ClaimService:
    return ClaimService(settings, db, cache, claimer, telegram)


@pytest.fixture
def scanner(settings, db, cache, source) -> Scanner:
    return Scanner(settings, db, cache, source)


@pytest.fixture
def services(settings, db, cache, claimer, telegram, claims) -> Services:
    return Services(settings, db, cache, claimer, telegram, claims)


@pytest.fixture
def add_account(db) -> Callable[..., dict]:
    def add(bot_name: str, claim_mode: str = "auto", claim_kinds: tuple[str, ...] = ("game",)) -> dict:
        return db.create_account(bot_name, bot_name.title(), claim_mode, list(claim_kinds))

    return add


@pytest.fixture
def tasks(cache) -> Callable[[], list[str]]:
    """Забрать из очереди все задачи в порядке выполнения."""

    def drain() -> list[str]:
        items = cache.redis.lrange(QUEUE, 0, -1)[::-1]
        cache.redis.delete(QUEUE)
        return items

    return drain


def fetcher(handler: Callable[[httpx.Request], httpx.Response], pauses: list[float] | None = None) -> HttpFetcher:
    """HTTP-клиент источников без сети и без настоящих пауз."""
    return HttpFetcher(httpx.MockTransport(handler), sleep=pauses.append if pauses is not None else lambda _: None)


def appdetails_response(request: httpx.Request) -> httpx.Response:
    app_id = request.url.params["appids"]
    return httpx.Response(200, json={app_id: load_fixture("steam_appdetails.json").get(app_id, {"success": False})})
