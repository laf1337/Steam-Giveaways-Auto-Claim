import json
import logging
import re
from collections.abc import Iterator

import httpx
import pytest
from conftest import giveaway

from app.claim_service import ClaimService
from app.claimers.base import ClaimResult
from app.i18n import EN
from app.notifier import CLAIM_LABELS, PROBLEMS, TelegramNotifier


class BotApi:
    """Мок Telegram Bot API."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.updates: list[dict] = []
        self.down = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path.startswith("/bot123:TOKEN/")
        method = request.url.path.rsplit("/", 1)[1]
        payload = json.loads(request.content) if request.content else dict(request.url.params)
        self.calls.append((method, payload))
        if self.down:
            return httpx.Response(502, text="Bad Gateway")
        result = {"sendMessage": {"message_id": 900}, "getUpdates": self.updates}.get(method, True)
        return httpx.Response(200, json={"ok": True, "result": result})

    def sent(self, method: str) -> list[dict]:
        return [payload for name, payload in self.calls if name == method]


@pytest.fixture
def bot(db) -> Iterator[BotApi]:
    """По умолчанию язык английский, поэтому ни в одном тесте в Telegram не должен уйти русский текст."""
    api = BotApi()
    yield api
    if db.get_language() == "en":
        assert not re.search("[а-яё]", json.dumps(api.calls, ensure_ascii=False), re.IGNORECASE)


@pytest.fixture
def notifier(settings, db, cache, bot) -> TelegramNotifier:
    return TelegramNotifier(settings, db, cache, httpx.MockTransport(bot))


@pytest.fixture
def service(settings, db, cache, claimer, notifier) -> ClaimService:
    return ClaimService(settings, db, cache, claimer, notifier)


def buttons(payload: dict) -> list[str]:
    return [b.get("callback_data") or b["url"] for row in payload["reply_markup"]["inline_keyboard"] for b in row]


def press(data: str, chat_id: int = 42, update_id: int = 1) -> dict:
    query = {"id": "q1", "data": data, "message": {"message_id": 900, "chat": {"id": chat_id}}}
    return {"update_id": update_id, "callback_query": query}


@pytest.fixture
def pending(db, scanner, source, add_account, tasks):
    """Раздача 1 с двумя заявками, ожидающими подтверждения."""
    add_account("main_acc", "confirm")
    add_account("alt_acc", "confirm")
    source.items = [giveaway(1, title="Cats & <Dogs>")]
    scanner.run()
    tasks()
    return {claim["bot_name"]: claim["id"] for claim in db.list_claims()[0]}


def claim_statuses(db) -> dict[str, str]:
    return {claim["bot_name"]: claim["status"] for claim in db.list_claims()[0]}


def test_giveaway_is_sent_once(db, scanner, source, notifier, bot):
    source.items = [giveaway(1, title="Cats & <Dogs>")]
    scanner.run()
    notifier.send_giveaway(1)
    notifier.send_giveaway(1)
    [message] = bot.sent("sendMessage")
    assert message["chat_id"] == "42"
    assert "Cats &amp; &lt;Dogs&gt;" in message["text"]
    assert "19.99 USD" in message["text"]
    assert "https://store.steampowered.com/app/1/" in message["text"]
    assert "reply_markup" not in message
    row = db.get_giveaway(1)
    assert row["notified_at"] is not None
    assert row["telegram_message_id"] == 900


def test_failed_delivery_is_retried_by_next_scan(db, scanner, source, notifier, bot, tasks):
    source.items = [giveaway(1)]
    scanner.run()
    tasks()
    bot.down = True
    notifier.send_giveaway(1)
    assert db.get_giveaway(1)["notified_at"] is None
    scanner.run()
    assert tasks() == ["notify:1"]


def test_buttons_are_attached_for_pending_claims(pending, notifier, bot):
    notifier.send_giveaway(1)
    assert buttons(bot.sent("sendMessage")[0]) == [
        "confirm_all:1",
        f"confirm:{pending['main_acc']}",
        f"confirm:{pending['alt_acc']}",
        "skip_all:1",
    ]


def test_many_accounts_get_panel_link(db, scanner, source, add_account, notifier, bot):
    for number in range(7):
        add_account(f"acc{number}", "confirm")
    source.items = [giveaway(1)]
    scanner.run()
    notifier.send_giveaway(1)
    assert buttons(bot.sent("sendMessage")[0]) == ["confirm_all:1", "https://steam.example.com/panel", "skip_all:1"]


def test_foreign_chat_is_ignored(db, pending, notifier, service, bot, tasks):
    for data in ("confirm_all:1", "skip_all:1", f"confirm:{pending['main_acc']}"):
        notifier.handle_update(press(data, chat_id=666), service)
    notifier.handle_update({"update_id": 1, "callback_query": {"id": "q", "data": "confirm_all:1"}}, service)
    assert set(claim_statuses(db).values()) == {"pending_confirm"}
    assert tasks() == []
    assert bot.calls == []


def test_confirm_one(db, pending, notifier, service, bot, tasks):
    notifier.send_giveaway(1)
    notifier.handle_update(press(f"confirm:{pending['main_acc']}"), service)
    assert claim_statuses(db) == {"main_acc": "queued", "alt_acc": "pending_confirm"}
    assert db.get_claim(pending["main_acc"])["trigger_source"] == "telegram"
    assert tasks() == [f"claim:{pending['main_acc']}"]
    assert bot.sent("answerCallbackQuery")[0]["callback_query_id"] == "q1"
    assert buttons(bot.sent("editMessageReplyMarkup")[0]) == [
        "confirm_all:1",
        f"confirm:{pending['alt_acc']}",
        "skip_all:1",
    ]


def test_confirm_all(db, pending, notifier, service, bot, tasks):
    notifier.send_giveaway(1)
    notifier.handle_update(press("confirm_all:1"), service)
    assert set(claim_statuses(db).values()) == {"queued"}
    assert sorted(tasks()) == sorted(f"claim:{claim_id}" for claim_id in pending.values())
    assert bot.sent("editMessageReplyMarkup") == [
        {"chat_id": "42", "message_id": 900, "reply_markup": {"inline_keyboard": []}}
    ]
    notifier.handle_update(press("confirm_all:1"), service)  # повторное нажатие
    assert tasks() == []
    assert bot.sent("answerCallbackQuery")[-1]["text"] == "This claim has already been handled"


def test_skip_all(db, pending, notifier, service, bot, tasks):
    notifier.send_giveaway(1)
    notifier.handle_update(press("skip_all:1"), service)
    assert set(claim_statuses(db).values()) == {"skipped"}
    assert tasks() == []
    assert buttons(bot.sent("editMessageReplyMarkup")[0]) == []


@pytest.mark.parametrize("data", ["", "confirm:", "confirm:1;DROP", "delete:1", "confirm:" + "9" * 40, None])
def test_malformed_callback_is_ignored(db, pending, notifier, service, data):
    notifier.handle_update(press(data), service)
    assert set(claim_statuses(db).values()) == {"pending_confirm"}


def test_poller_stores_offset(cache, pending, notifier, service, bot):
    bot.updates = [press("skip_all:1", update_id=70), press("skip_all:1", update_id=71)]
    notifier.poll_once(service)
    request = bot.sent("getUpdates")[0]
    assert (request["timeout"], request["offset"]) == ("30", "0")
    assert json.loads(request["allowed_updates"]) == ["callback_query"]
    assert cache.get_tg_offset() == 72


def test_claim_result_message(db, pending, notifier, bot):
    claim = db.get_claim(pending["main_acc"])
    notifier.send_claim_result(claim, ClaimResult("claimed"))
    notifier.send_claim_result(claim, ClaimResult("failed", error="<b>x"))
    texts = [message["text"] for message in bot.sent("sendMessage")]
    assert "Main_Acc: ✅ added to the library" in texts[0]
    assert "❌ failed: &lt;b&gt;x" in texts[1]


def test_asf_alert_is_deduplicated(cache, db, add_account, notifier, bot):
    account = add_account("main_acc") | {"asf_status": "needs_2fa"}
    notifier.alert_account(account)
    notifier.alert_account(account)
    [message] = bot.sent("sendMessage")
    assert "2FA" in message["text"]
    assert "https://steam.example.com/panel" in message["text"]
    assert 0 < cache.redis.ttl("alert:asf:main_acc:needs_2fa") <= 6 * 3600

    notifier.alert_account(account | {"asf_status": "offline"})  # другая проблема - отдельный алерт
    notifier.alert_account(account | {"asf_status": "online"})
    assert len(bot.sent("sendMessage")) == 2


def test_undelivered_alert_is_sent_later(add_account, notifier, bot):
    account = add_account("main_acc") | {"asf_status": "offline"}
    bot.down = True
    notifier.alert_account(account)
    bot.down = False
    notifier.alert_account(account)
    assert len(bot.sent("sendMessage")) == 2


def test_disabled_telegram_sends_nothing(settings, db, cache, scanner, source, bot):
    off = settings.model_copy(update={"telegram_token": ""})
    notifier = TelegramNotifier(off, db, cache, httpx.MockTransport(bot))
    source.items = [giveaway(1)]
    scanner.run()
    notifier.send_giveaway(1)
    notifier.refresh_buttons(1)
    assert not notifier.enabled
    assert bot.calls == []
    assert db.get_giveaway(1)["notified_at"] is None


def test_token_is_not_logged(settings, db, cache, scanner, source, caplog):
    def offline(request):
        raise httpx.ConnectError(f"failed {request.url}", request=request)

    source.items = [giveaway(1)]
    scanner.run()
    with caplog.at_level(logging.INFO, logger="app"):
        TelegramNotifier(settings, db, cache, httpx.MockTransport(offline)).send_giveaway(1)
    assert "не отправлена" in caplog.text
    assert "TOKEN" not in caplog.text


def test_every_status_has_english_text():
    assert {*CLAIM_LABELS.values(), *PROBLEMS.values()} <= set(EN)


def test_license_error_is_translated(db, pending, notifier, bot):
    claim = db.get_claim(pending["main_acc"])
    notifier.send_claim_result(claim, ClaimResult("failed", error="лицензия не выдана"))
    notifier.send_claim_result(claim, ClaimResult("failed", error="bot_not_connected"))
    texts = [message["text"] for message in bot.sent("sendMessage")]
    assert "Steam did not grant the license" in texts[0]
    assert "the account is not connected to Steam" in texts[1]


def test_language_switch_applies_to_next_message(db, pending, notifier, service, bot):
    db.set_language("ru")
    notifier.send_giveaway(1)
    [message] = bot.sent("sendMessage")
    assert "Цена до раздачи: 19.99 USD" in message["text"]
    assert "ждёт подтверждения" in message["text"]
    assert "Забрать на все ожидающие" in json.dumps(message, ensure_ascii=False)
    db.set_language("en")
    notifier.handle_update(press(f"confirm:{pending['main_acc']}"), service)
    assert bot.sent("answerCallbackQuery")[0]["text"] == "Queued"
    # Кнопки уже отправленного сообщения тоже переходят на новый язык
    assert "Claim on all pending accounts" in json.dumps(bot.sent("editMessageReplyMarkup")[0])
    bot.calls.clear()
