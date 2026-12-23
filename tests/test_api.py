import psycopg
import pytest
import redis
from conftest import STATUSES, giveaway
from fastapi.testclient import TestClient

from app.main import create_app

KEY = {"X-API-Key": "test-key"}
ACCOUNT = {
    "bot_name": "main_acc",
    "display_name": "Основной",
    "steam_login": "my_login",
    "steam_password": "S3cret-Pass",
    "claim_mode": "confirm",
    "claim_kinds": ["game", "dlc"],
}


@pytest.fixture
def client(services) -> TestClient:
    return TestClient(create_app(services), raise_server_exceptions=False)


@pytest.fixture
def scan(scanner, source, tasks):
    def run(*items) -> None:
        source.items = list(items)
        scanner.run()
        tasks()

    return run


# --- health, панель, ключ ---


def test_health(client, services, claimer, monkeypatch):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "ok", "redis": "ok", "asf": "ok"}

    claimer.down = True
    response = client.get("/health")
    assert (response.status_code, response.json()["status"], response.json()["asf"]) == (200, "degraded", "error")

    def broken():
        raise redis.exceptions.ConnectionError

    with monkeypatch.context() as patch:
        patch.setattr(services.cache, "ping", broken)
        response = client.get("/health")
        assert (response.status_code, response.json()["redis"]) == (503, "error")
    with monkeypatch.context() as patch:
        patch.setattr(services.db, "ping", broken)
        response = client.get("/health")
        assert (response.status_code, response.json()["db"]) == (503, "error")


def test_panel_and_static(client):
    root = client.get("/", follow_redirects=False)
    assert (root.status_code, root.headers["location"]) == (302, "/panel")
    page = client.get("/panel")
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert "Раздачи Steam" in page.text
    for asset in ("/static/app.js", "/static/i18n.js", "/static/styles.css"):
        assert asset in page.text
        response = client.get(asset)
        assert (response.status_code, response.headers["cache-control"]) == (200, "no-cache")
        cached = client.get(asset, headers={"If-None-Match": response.headers["etag"]})
        assert (cached.status_code, cached.headers["cache-control"]) == (304, "no-cache")
    assert page.headers["cache-control"] == "no-cache"
    assert client.get("/docs").status_code == 200
    assert "test-key" not in page.text + client.get("/static/app.js").text


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/scans"),
        ("POST", "/giveaways/1/claimed"),
        ("POST", "/giveaways/1/claim"),
        ("GET", "/accounts"),
        ("POST", "/accounts"),
        ("PATCH", "/accounts/1"),
        ("DELETE", "/accounts/1"),
        ("POST", "/accounts/1/input"),
        ("POST", "/accounts/sync"),
        ("GET", "/claims"),
        ("POST", "/claims/1/confirm"),
        ("POST", "/claims/1/skip"),
        ("GET", "/settings"),
        ("PATCH", "/settings"),
    ],
)
def test_protected_routes_require_key(client, method, path):
    assert client.request(method, path).status_code == 401
    assert client.request(method, path, headers={"X-API-Key": "wrong"}).status_code == 401


def test_language_setting(client, db):
    assert client.get("/settings", headers=KEY).json() == {"language": "en"}
    for language in ("ru", "en", "ru"):
        assert client.patch("/settings", json={"language": language}, headers=KEY).json() == {"language": language}
        assert client.get("/settings", headers=KEY).json() == {"language": language}
    assert client.patch("/settings", json={"language": "de"}, headers=KEY).status_code == 400
    assert db.get_language() == "ru"


def test_app_refuses_to_start_without_api_key(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # чтобы не прочитать настоящий .env
    monkeypatch.setenv("API_KEY", "")
    with pytest.raises(RuntimeError, match="API_KEY"), TestClient(create_app()):
        pass


def test_storage_failure_returns_503(client, services, monkeypatch):
    def down(*_, **__):
        raise psycopg.OperationalError("postgresql://user:password@db")

    monkeypatch.setattr(services.db, "list_scans", down)
    response = client.get("/scans")
    assert response.status_code == 503
    assert "password" not in response.text


# --- раздачи ---


def test_giveaways_response_and_filters(client, scan, add_account, db):
    add_account("main_acc")
    scan(giveaway(1), giveaway(2, kind="dlc"), giveaway(3))
    db.finish_claim(1, "claimed", None, "OK")
    scan(giveaway(1), giveaway(2, kind="dlc"))
    scan(giveaway(1), giveaway(2, kind="dlc"))  # раздача 3 завершилась

    page = client.get("/giveaways").json()
    assert page["total"] == 3
    active = client.get("/giveaways", params={"status": "active"}).json()
    assert {item["app_id"] for item in active["items"]} == {1, 2}
    ended = client.get("/giveaways", params={"status": "ended"}).json()
    assert [item["app_id"] for item in ended["items"]] == [3]
    dlc = client.get("/giveaways", params={"status": "active", "kind": "dlc"}).json()
    assert [item["app_id"] for item in dlc["items"]] == [2]
    limited = client.get("/giveaways", params={"limit": 1, "offset": 1}).json()
    assert (len(limited["items"]), limited["total"]) == (1, 3)

    game = next(item for item in active["items"] if item["app_id"] == 1)
    assert game["claimed"] is True
    assert game["started_at"].endswith("Z")
    [claim] = game["claims"]
    assert (claim["bot_name"], claim["status"], claim["last_error"]) == ("main_acc", "claimed", None)
    assert claim["claimed_at"]
    assert client.get(f"/giveaways/{game['id']}").json() == game
    assert client.get("/giveaways/999").status_code == 404


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 101}, {"offset": -1}, {"status": "x"}, {"kind": "x"}])
def test_giveaways_reject_bad_filters(client, params):
    assert client.get("/giveaways", params=params).status_code == 400


def test_active_giveaways_are_cached_and_invalidated(client, services, scan, cache, monkeypatch):
    scan(giveaway(1))
    first = client.get("/giveaways", params={"status": "active"}).json()
    [key] = cache.redis.keys("cache:giveaways:active:*")
    assert 0 < cache.redis.ttl(key) <= 60

    with monkeypatch.context() as patch:
        patch.setattr(services.db, "list_giveaways", lambda **_: pytest.fail("ответ должен прийти из кэша"))
        assert client.get("/giveaways", params={"status": "active"}).json() == first

    client.post("/giveaways/1/claimed", headers=KEY)
    assert client.get("/giveaways", params={"status": "active"}).json()["items"][0]["claimed"] is True
    scan(giveaway(1), giveaway(2))
    assert client.get("/giveaways", params={"status": "active"}).json()["total"] == 2


def test_manual_mark_is_idempotent(client, scan, db):
    scan(giveaway(1))
    assert client.post("/giveaways/1/claimed", headers=KEY).json()["claimed"] is True
    marked_at = db.get_giveaway(1)["manual_claimed_at"]
    assert client.post("/giveaways/1/claimed", headers=KEY).status_code == 200
    assert db.get_giveaway(1)["manual_claimed_at"] == marked_at
    assert client.post("/giveaways/9/claimed", headers=KEY).status_code == 404


def test_claim_giveaway(client, scan, add_account, db, tasks, telegram):
    first, second = add_account("one", "off"), add_account("two", "off")
    scan(giveaway(1))
    response = client.post("/giveaways/1/claim", headers=KEY, json={"account_ids": [first["id"]]})
    assert response.status_code == 202
    [claim_id] = response.json()["claim_ids"]
    assert db.get_claim(claim_id)["trigger_source"] == "api"
    assert tasks() == [f"claim:{claim_id}"]
    assert telegram.refreshed == [1]

    db.finish_claim(claim_id, "claimed", None, None)
    response = client.post("/giveaways/1/claim?source=panel", headers=KEY)  # пустое тело - все остальные
    [other] = response.json()["claim_ids"]
    assert (db.get_claim(other)["account_id"], db.get_claim(other)["trigger_source"]) == (second["id"], "panel")
    assert client.post("/giveaways/9/claim", headers=KEY).status_code == 404
    assert client.post("/giveaways/1/claim", headers=KEY, json={"account_ids": [99]}).status_code == 404


def test_history(client, scan):
    scan(giveaway(1))
    scan()
    scan()
    scan(giveaway(1))
    history = client.get("/games/1/history").json()
    assert history["total"] == 2
    assert [item["ended_at"] is None for item in history["items"]] == [True, False]
    assert client.get("/games/2/history").status_code == 404


def test_stats(client, scan, add_account, db):
    empty = client.get("/stats").json()
    assert empty == {"by_month": [], "saved": [], "average_duration_hours": None, "claimed_copies": 0}

    add_account("one")
    add_account("two")
    scan(giveaway(1), giveaway(2, original_price=500, currency="EUR"), giveaway(3), giveaway(4, original_price=None))
    for claim in db.list_claims()[0]:
        if claim["app_id"] == 1:
            db.finish_claim(claim["id"], "claimed", None, None)
        elif claim["app_id"] == 3:
            db.finish_claim(claim["id"], "already_owned", None, None)
    by_app = {item["app_id"]: item["id"] for item in db.list_giveaways()[0]}
    db.mark_manual_claimed(by_app[2])
    db.mark_manual_claimed(by_app[1])  # не удваивает уже посчитанные копии
    with db.pool.connection() as conn:
        conn.execute("UPDATE giveaways SET ended_at = started_at + interval '36 hours' WHERE app_id = 3")

    stats = client.get("/stats").json()
    assert stats["claimed_copies"] == 3
    assert stats["saved"] == [{"currency": "EUR", "amount": 500}, {"currency": "USD", "amount": 2 * 1999}]
    assert stats["average_duration_hours"] == pytest.approx(36)
    assert [month["count"] for month in stats["by_month"]] == [4]


def test_scans(client, scan, tasks):
    scan(giveaway(1))
    scan()
    items = client.get("/scans").json()["items"]
    assert [(item["status"], item["found_count"]) for item in items] == [("ok", 0), ("ok", 1)]
    assert len(client.get("/scans", params={"limit": 1}).json()["items"]) == 1
    assert client.post("/scans", headers=KEY).status_code == 202
    assert tasks() == ["scan"]


# --- аккаунты ---


def test_add_account_never_stores_or_returns_password(client, claimer, db, cache):
    response = client.post("/accounts", headers=KEY, json=ACCOUNT)
    assert response.status_code == 201
    assert response.json()["claim_kinds"] == ["game", "dlc"]
    assert claimer.calls == [("add_bot", "main_acc", "my_login", "S3cret-Pass")]

    with db.pool.connection() as conn:
        stored = str(conn.execute("SELECT * FROM steam_accounts").fetchall())
    redis_dump = str([cache.redis.dump(key) for key in cache.redis.keys("*")])
    for text in (response.text, client.get("/accounts", headers=KEY).text, stored, redis_dump):
        assert "S3cret-Pass" not in text
        assert "steam_password" not in text


@pytest.mark.parametrize(
    "changes",
    [
        {"bot_name": "ASF"},
        {"bot_name": "два слова"},
        {"bot_name": "main\n"},
        {"display_name": ""},
        {"claim_mode": "maybe"},
        {"claim_kinds": ["music"]},
        {"steam_login": None},
    ],
)
def test_add_account_validation_does_not_echo_password(client, claimer, changes):
    response = client.post("/accounts", headers=KEY, json=ACCOUNT | changes)
    assert response.status_code == 400
    assert "S3cret-Pass" not in response.text
    assert claimer.calls == []


def test_missing_field_does_not_echo_password(client):
    # для пропущенного поля Pydantic кладёт в описание ошибки всё тело запроса
    body = {name: value for name, value in ACCOUNT.items() if name != "steam_login"}
    response = client.post("/accounts", headers=KEY, json=body)
    assert response.status_code == 400
    assert "steam_login" in response.text
    assert "S3cret-Pass" not in response.text


def test_add_account_conflict_and_asf_failure(client, claimer, db):
    assert client.post("/accounts", headers=KEY, json=ACCOUNT).status_code == 201
    assert client.post("/accounts", headers=KEY, json=ACCOUNT).status_code == 409
    assert client.post("/accounts", headers=KEY, json=ACCOUNT | {"bot_name": "MAIN_ACC"}).status_code == 409
    assert len(claimer.calls) == 1

    claimer.down = True
    assert client.post("/accounts", headers=KEY, json=ACCOUNT | {"bot_name": "other"}).status_code == 502
    assert [account["bot_name"] for account in db.list_accounts()] == ["main_acc"]


def test_update_account(client, claimer, add_account):
    account = add_account("main_acc")
    url = f"/accounts/{account['id']}"
    body = client.patch(url, headers=KEY, json={"claim_mode": "off", "claim_kinds": [], "display_name": "Имя"}).json()
    assert (body["claim_mode"], body["claim_kinds"], body["display_name"]) == ("off", [], "Имя")
    assert claimer.calls == []

    assert client.patch(url, headers=KEY, json={"enabled": False}).json()["enabled"] is False
    client.patch(url, headers=KEY, json={"enabled": False})
    client.patch(url, headers=KEY, json={"enabled": True})
    assert claimer.calls == [("stop_bot", "main_acc"), ("start_bot", "main_acc")]

    claimer.down = True
    assert client.patch(url, headers=KEY, json={"enabled": False}).status_code == 502
    assert client.get("/accounts", headers=KEY).json()["items"][0]["enabled"] is True
    assert client.patch(url, headers=KEY, json={"claim_mode": "x"}).status_code == 400
    assert client.patch("/accounts/99", headers=KEY, json={}).status_code == 404


def test_delete_account(client, claimer, scan, add_account, db):
    account = add_account("main_acc")
    scan(giveaway(1))
    claimer.down = True
    assert client.delete(f"/accounts/{account['id']}", headers=KEY).status_code == 502
    claimer.down = False
    assert client.delete(f"/accounts/{account['id']}", headers=KEY).status_code == 204
    assert claimer.calls == [("delete_bot", "main_acc")]
    assert db.list_claims() == ([], 0)
    assert client.delete(f"/accounts/{account['id']}", headers=KEY).status_code == 404


def test_account_input(client, claimer, add_account):
    url = f"/accounts/{add_account('main_acc')['id']}/input"
    code = {"input_type": "TwoFactorAuthentication", "value": "AB2CD"}
    assert client.post(url, headers=KEY, json=code).status_code == 200
    assert claimer.calls == [("submit_input", "main_acc", "TwoFactorAuthentication", "AB2CD")]
    bad = client.post(url, headers=KEY, json=code | {"value": "AB 2CD"})
    assert bad.status_code == 400
    assert "AB 2CD" not in bad.text
    assert client.post(url, headers=KEY, json=code | {"input_type": "Cryptkey"}).status_code == 400
    assert client.post("/accounts/99/input", headers=KEY, json=code).status_code == 404
    claimer.down = True
    assert client.post(url, headers=KEY, json=code).status_code == 502


def test_sync_accounts(client, claimer, add_account):
    add_account("main_acc")
    claimer.bots = {"main_acc": STATUSES["online"]}
    body = client.post("/accounts/sync", headers=KEY).json()
    assert body["items"][0]["asf_status"] == "online"
    claimer.down = True
    assert client.post("/accounts/sync", headers=KEY).status_code == 502


# --- заявки ---


def test_claims_list_confirm_and_skip(client, scan, add_account, db, tasks, telegram):
    one, _ = add_account("one", "confirm"), add_account("two", "confirm")
    scan(giveaway(1), giveaway(2))
    page = client.get("/claims", headers=KEY, params={"status": "pending_confirm"}).json()
    assert page["total"] == 4
    assert {"title", "url", "display_name"} <= page["items"][0].keys()
    mine = client.get("/claims", headers=KEY, params={"account_id": one["id"], "giveaway_id": 1, "limit": 5}).json()
    assert mine["total"] == 1
    first = mine["items"][0]["id"]

    response = client.post(f"/claims/{first}/confirm?source=panel", headers=KEY)
    assert (response.status_code, response.json()["status"]) == (202, "queued")
    assert response.json()["trigger_source"] == "panel"
    assert tasks() == [f"claim:{first}"]
    assert telegram.refreshed == [1]
    assert client.post(f"/claims/{first}/confirm", headers=KEY).status_code == 409
    assert client.post(f"/claims/{first}/skip", headers=KEY).status_code == 409

    db.finish_claim(first, "failed", "x", None)
    retry = client.post(f"/claims/{first}/confirm", headers=KEY)
    assert (retry.status_code, retry.json()["trigger_source"]) == (202, "api")

    other = next(item["id"] for item in page["items"] if item["id"] != first)
    assert client.post(f"/claims/{other}/skip", headers=KEY).json()["status"] == "skipped"
    assert client.post("/claims/999/confirm", headers=KEY).status_code == 404
    assert client.post("/claims/999/skip", headers=KEY).status_code == 404
