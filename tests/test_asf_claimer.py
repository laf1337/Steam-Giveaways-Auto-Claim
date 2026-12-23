import json

import httpx
import pytest

from app.claimers.asf import ASFClaimer
from app.claimers.base import AccountLiveStatus, ClaimerError, ClaimResult
from asf.init_config import main as init_main
from asf.init_config import write_configs


class FakeASF:
    """Мок IPC API с ответами в формате ASF 7."""

    def __init__(self) -> None:
        self.bot = {"IsConnectedAndLoggedOn": True, "RequiredInput": 0}
        self.owned = False
        self.licenses: dict[str, str] = {}
        self.input_reply = "Done!"
        self.requests: list[httpx.Request] = []
        self.commands: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        result = None
        if path in ("/Api/Bot/ASF", "/Api/Bot/main") and request.method == "GET":
            result = {"main": self.bot}
        elif path == "/Api/ASF/Encrypt":
            result = "ENCRYPTED"
        elif path == "/Api/Command":
            command = json.loads(request.content)["Command"]
            self.commands.append(command)
            result = "<main> " + self.reply(command)
        return httpx.Response(200, json={"Message": "OK", "Success": True, "Result": result})

    def reply(self, command: str) -> str:
        name, _, target = command.split(" ", 2)
        if name == "owns":
            return f"Owned already: {target} | Game" if self.owned else f"Not owned yet: {target}"
        if name == "addlicense":
            return f"ID: {target} | Status: {self.licenses[target]}"
        return self.input_reply


@pytest.fixture
def asf() -> FakeASF:
    return FakeASF()


@pytest.fixture
def pauses() -> list[float]:
    return []


@pytest.fixture
def client(asf, pauses) -> ASFClaimer:
    return ASFClaimer("http://asf:1242", "ipc-secret", httpx.MockTransport(asf), pauses.append)


def test_sends_authentication_header(asf, client):
    client.ping()
    client.get_statuses()
    assert [request.headers["Authentication"] for request in asf.requests] == ["ipc-secret"] * 2


def test_new_bot_password_is_encrypted_and_farming_disabled(asf, client):
    client.add_bot("main", "login", "p@ss word")
    encrypt, create, _ = asf.requests
    assert json.loads(encrypt.content) == {"CryptoMethod": 1, "StringToEncrypt": "p@ss word"}
    assert (create.method, create.url.path) == ("POST", "/Api/Bot/main")
    assert json.loads(create.content)["BotConfig"] == {
        "Enabled": True,
        "SteamLogin": "login",
        "SteamPassword": "ENCRYPTED",
        "PasswordFormat": 1,
        "OnlineStatus": 0,
        "FarmingPreferences": 9,  # FarmingPausedByDefault | FarmPriorityQueueOnly
    }


def test_add_bot_waits_until_asf_registers_it(pauses):
    replies = iter([{}, {}, {"main": {}}])

    def reply(request):
        result = next(replies) if request.method == "GET" else "ENCRYPTED"
        return httpx.Response(200, json={"Success": True, "Result": result})

    ASFClaimer("http://asf:1242", "x", httpx.MockTransport(reply), pauses.append).add_bot("main", "l", "p")
    assert len(pauses) == 2
    assert next(replies, None) is None


@pytest.mark.parametrize("status, tries", [(200, 20), (500, 0)])
def test_unregistered_bot_does_not_fail_add(pauses, status, tries):
    def reply(request):
        if request.method == "GET":
            return httpx.Response(status, json={"Success": True, "Result": {}})
        return httpx.Response(200, json={"Success": True, "Result": "ENCRYPTED"})

    ASFClaimer("http://asf:1242", "x", httpx.MockTransport(reply), pauses.append).add_bot("main", "l", "p")
    assert len(pauses) == tries


@pytest.mark.parametrize("name", ["", "ASF", "asf", "a b", "a,b", "бот", "x" * 33, "main\n", "../ASF"])
def test_invalid_bot_name_is_rejected_everywhere(asf, client, name):
    for call in (
        lambda: client.claim(name, 1, None),
        lambda: client.add_bot(name, "l", "p"),
        lambda: client.start_bot(name),
        lambda: client.stop_bot(name),
        lambda: client.delete_bot(name),
        lambda: client.submit_input(name, "SteamGuard", "ABCDE"),
    ):
        with pytest.raises(ValueError):
            call()
    assert asf.requests == []


@pytest.mark.parametrize("value", ["", "12 345", "12345\n", "12345\r\nexit", "1\t2", "1\x00", "1\u00a02"])
def test_invalid_code_is_rejected(asf, client, value):
    with pytest.raises(ValueError):
        client.submit_input("main", "TwoFactorAuthentication", value)
    with pytest.raises(ValueError):
        client.submit_input("main", "Cryptkey", "12345")
    assert asf.requests == []


def test_code_is_sent_and_bot_started(asf, client):
    client.submit_input("main", "TwoFactorAuthentication", "AB2CD")
    assert asf.commands == ["input main TwoFactorAuthentication AB2CD"]
    assert asf.requests[-1].url.path == "/Api/Bot/main/Start"

    asf.input_reply = "Failed!"
    with pytest.raises(ValueError):
        client.submit_input("main", "TwoFactorAuthentication", "1")


def test_owned_game_is_not_claimed_again(asf, client):
    asf.owned = True
    assert client.claim("main", 10, 20) == ClaimResult("already_owned")
    assert asf.commands == ["owns main app/10"]


def test_package_is_tried_first(asf, client):
    asf.licenses = {"sub/20": "OK/NoDetail"}
    result = client.claim("main", 10, 20)
    assert (result.status, result.raw_response) == ("claimed", "<main> ID: sub/20 | Status: OK/NoDetail")
    assert asf.commands == ["owns main app/10", "addlicense main sub/20"]


@pytest.mark.parametrize("failure", ["Fail/NoLicense", "Invalid/InvalidPackage", "Fail/NoDetail"])
def test_falls_back_to_app_after_package_failure(asf, client, pauses, failure):
    asf.licenses = {"sub/20": failure, "app/10": "OK | Items: app/10, sub/20"}
    assert client.claim("main", 10, 20).status == "claimed"
    assert asf.commands[1:] == ["addlicense main sub/20", "addlicense main app/10"]
    assert len(pauses) == 1  # между командами addlicense выдержана пауза
    assert 1.5 < pauses[0] <= 2.0


def test_app_is_used_when_package_is_unknown(asf, client):
    asf.licenses = {"app/10": "OK | Items: app/10"}
    assert client.claim("main", 10, None).status == "claimed"
    assert asf.commands[1:] == ["addlicense main app/10"]


@pytest.mark.parametrize("status", ["Fail/AlreadyPurchased", "AlreadyOwned"])
def test_already_purchased_means_owned(asf, client, status):
    asf.licenses = {"sub/20": status}
    assert client.claim("main", 10, 20).status == "already_owned"


def test_rate_limit_stops_attempts(asf, client):
    asf.licenses = {"sub/20": "RateLimitExceeded/NoDetail"}
    result = client.claim("main", 10, 20)
    assert (result.status, result.error) == ("failed", "RateLimitExceeded/NoDetail")
    assert len(asf.commands) == 2


def test_ok_without_granted_items_is_checked_with_owns(asf, client):
    asf.licenses = {"app/10": "OK | Items: No apps or packages granted"}
    result = client.claim("main", 10, None)
    assert (result.status, result.error) == ("failed", "лицензия не выдана")
    assert asf.commands[-1] == "owns main app/10"


def test_long_answer_is_cut(asf, client):
    asf.licenses = {"app/10": "Fail " + "x" * 1000}
    assert len(client.claim("main", 10, None).raw_response) == 500


def test_offline_bot_is_not_used(asf, client):
    asf.bot = {"IsConnectedAndLoggedOn": False, "RequiredInput": 0}
    assert client.claim("main", 10, 20) == ClaimResult("failed", error="bot_not_connected")
    assert asf.commands == []


@pytest.mark.parametrize(
    ("bot", "expected"),
    [
        ({"IsConnectedAndLoggedOn": True, "RequiredInput": 5}, AccountLiveStatus("online")),
        ({"IsConnectedAndLoggedOn": False, "RequiredInput": 0}, AccountLiveStatus("offline")),
        ({"IsConnectedAndLoggedOn": False, "RequiredInput": None}, AccountLiveStatus("offline")),
        ({"IsConnectedAndLoggedOn": False, "RequiredInput": "None"}, AccountLiveStatus("offline")),
        ({"RequiredInput": 5}, AccountLiveStatus("needs_2fa", "TwoFactorAuthentication")),
        (
            {"RequiredInput": "TwoFactorAuthentication"},
            AccountLiveStatus("needs_2fa", "TwoFactorAuthentication"),
        ),
        ({"RequiredInput": 3}, AccountLiveStatus("needs_steam_guard", "SteamGuard")),
        ({"RequiredInput": 4}, AccountLiveStatus("needs_input", "SteamParentalCode")),
        ({"RequiredInput": "DeviceConfirmation"}, AccountLiveStatus("needs_input", "DeviceConfirmation")),
    ],
)
def test_status_mapping(asf, client, bot, expected):
    asf.bot = bot
    assert client.get_statuses() == {"main": expected}


def test_delete_is_idempotent(asf, client):
    client.delete_bot("main")
    assert asf.requests[-1].method == "DELETE"
    client.delete_bot("unknown")
    assert asf.requests[-1].method == "GET"


@pytest.mark.parametrize("status", [400, 401, 403, 500])
def test_http_errors_do_not_leak_password(status):
    transport = httpx.MockTransport(lambda _: httpx.Response(status, json={"Message": "bad p@ssw0rd"}))
    with pytest.raises(ClaimerError) as error:
        ASFClaimer("http://asf:1242", "x", transport).add_bot("main", "login", "p@ssw0rd")
    assert "p@ssw0rd" not in str(error.value)


def test_network_error_is_claimer_error():
    def offline(request):
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(ClaimerError):
        ASFClaimer("http://asf:1242", "x", httpx.MockTransport(offline)).ping()


# --- init-скрипт контейнера ---


def test_init_does_not_touch_config_rewritten_by_asf(tmp_path):
    rewritten = '{"Headless":true,"AutoRestart":false,"UpdateChannel":0,"IPCPassword":"one"}'
    (tmp_path / "ASF.json").write_text(rewritten, encoding="utf-8")
    write_configs(tmp_path, "one")
    assert (tmp_path / "ASF.json").read_text(encoding="utf-8") == rewritten


def test_init_creates_configs_and_keeps_bots_and_user_settings(tmp_path):
    write_configs(tmp_path, "one")
    assert json.loads((tmp_path / "ASF.json").read_text()) == {
        "Headless": True,
        "IPC": True,
        "IPCPassword": "one",
        "AutoRestart": False,
        "UpdateChannel": 0,
    }
    ipc = json.loads((tmp_path / "IPC.config").read_text())
    assert ipc["Kestrel"]["Endpoints"]["HTTP"]["Url"] == "http://*:1242"

    (tmp_path / "main.json").write_text("bot")
    config = json.loads((tmp_path / "ASF.json").read_text()) | {"SteamOwnerID": "1"}
    (tmp_path / "ASF.json").write_text(json.dumps(config))
    write_configs(tmp_path, "two")
    updated = json.loads((tmp_path / "ASF.json").read_text())
    assert (updated["IPCPassword"], updated["SteamOwnerID"]) == ("two", "1")
    assert (tmp_path / "main.json").read_text() == "bot"


@pytest.mark.parametrize(("password", "cryptkey"), [("", "k" * 32), ("secret", ""), ("secret", "short")])
def test_init_refuses_missing_secrets(monkeypatch, tmp_path, password, cryptkey):
    monkeypatch.setenv("ASF_IPC_PASSWORD", password)
    monkeypatch.setenv("ASF_CRYPTKEY", cryptkey)
    monkeypatch.setenv("ASF_CONFIG_DIR", str(tmp_path))
    with pytest.raises(SystemExit):
        init_main()
    assert list(tmp_path.iterdir()) == []
