"""Telegram: уведомления о раздачах, кнопки подтверждения, алерты и опрос нажатий."""

import json
import logging
import re
from html import escape
from typing import TYPE_CHECKING, Any

import httpx

from app.cache import Cache
from app.claimers.base import ClaimResult
from app.config import Settings
from app.db import Database, Row
from app.i18n import error_text, t

if TYPE_CHECKING:
    from app.claim_service import ClaimService

NOTIFY_LOCK_TTL = 60
POLL_TIMEOUT = 30
MAX_ACCOUNT_BUTTONS = 6

CLAIM_LABELS = {
    "pending_confirm": "⏳ ждёт подтверждения",
    "queued": "🔄 в очереди на автозабор",
    "claiming": "🔄 забирается",
    "claimed": "✅ добавлена в библиотеку",
    "already_owned": "ℹ️ уже в библиотеке",
    "skipped": "⏭ пропущено",
    "failed": "❌ ошибка",
}
PROBLEMS = {
    "needs_2fa": "требуется код 2FA",
    "needs_steam_guard": "требуется код Steam Guard",
    "needs_input": "Steam запрашивает дополнительные данные",
    "offline": "аккаунт не подключён к Steam",
    "error": "ASF не отвечает или не знает этот аккаунт",
}
CALLBACK = re.compile(r"(confirm|confirm_all|skip_all):(\d{1,18})")

log = logging.getLogger(__name__)


class TelegramError(Exception):
    """Telegram недоступен или отклонил запрос."""


class TelegramNotifier:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        cache: Cache,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._db = db
        self._cache = cache
        self._chat_id = settings.telegram_chat_id
        self._panel_url = settings.panel_public_url
        self.enabled = bool(settings.telegram_token and settings.telegram_chat_id)
        if not self.enabled:
            log.warning("TELEGRAM_TOKEN или TELEGRAM_CHAT_ID не заданы: Telegram отключён")
        self._client = httpx.Client(
            base_url=f"https://api.telegram.org/bot{settings.telegram_token}/", timeout=15, transport=transport
        )

    def _call(self, method: str, *, timeout: float = 15, **request: Any) -> Any:
        """request - json=... для POST или params=... для GET."""
        verb = "GET" if "params" in request else "POST"
        # В ошибку не попадает URL запроса: в нём токен бота
        try:
            body = self._client.request(verb, method, timeout=timeout, **request).json()
        except (httpx.HTTPError, ValueError) as exc:
            raise TelegramError(f"{method}: {type(exc).__name__}") from None
        if not isinstance(body, dict) or not body.get("ok"):
            raise TelegramError(f"{method}: {body.get('description') if isinstance(body, dict) else 'не JSON-объект'}")
        return body["result"]

    def _send(self, text: str, keyboard: list | None = None) -> int:
        payload: dict[str, Any] = {"chat_id": self._chat_id, "text": text, "parse_mode": "HTML"}
        if keyboard:
            payload["reply_markup"] = {"inline_keyboard": keyboard}
        return self._call("sendMessage", json=payload)["message_id"]

    def _send_quietly(self, text: str) -> bool:
        try:
            self._send(text)
        except TelegramError as exc:
            log.warning("Не удалось отправить сообщение: %s", exc)
            return False
        return True

    # --- новая раздача ---

    def send_giveaway(self, giveaway_id: int) -> None:
        """Выполнить задачу notify:<id>. При сбое notified_at остаётся NULL, и скан повторит задачу."""
        if not self.enabled:
            return
        with self._cache.lock(f"notify:{giveaway_id}", NOTIFY_LOCK_TTL) as acquired:
            if not acquired:
                return
            giveaway = self._db.get_giveaway(giveaway_id)
            if giveaway is None or giveaway["notified_at"]:
                return
            try:
                message_id = self._send(_giveaway_text(giveaway, self._db.get_language()), self._keyboard(giveaway))
            except TelegramError as exc:
                log.warning("Раздача %s не отправлена: %s", giveaway_id, exc)
                return
            self._db.mark_notified(giveaway_id, message_id)

    def _keyboard(self, giveaway: Row) -> list[list[dict[str, str]]]:
        pending = [claim for claim in giveaway["claims"] if claim["status"] == "pending_confirm"]
        if not pending:
            return []
        language = self._db.get_language()
        rows = [
            [{"text": t("✅ Забрать на все ожидающие", language), "callback_data": f"confirm_all:{giveaway['id']}"}]
        ]
        if len(pending) <= MAX_ACCOUNT_BUTTONS:
            rows += [
                [{"text": f"✅ {claim['display_name']}", "callback_data": f"confirm:{claim['id']}"}]
                for claim in pending
            ]
        elif self._panel_url:
            rows.append([{"text": t("Выбрать аккаунты в панели", language), "url": self._panel_url}])
        rows.append([{"text": t("❌ Пропустить", language), "callback_data": f"skip_all:{giveaway['id']}"}])
        return rows

    def refresh_buttons(self, giveaway_id: int) -> None:
        """Привести кнопки к текущим заявкам; когда ожидающих нет, кнопки снимаются. Best-effort."""
        if not self.enabled:
            return
        giveaway = self._db.get_giveaway(giveaway_id)
        if giveaway is None or not giveaway["telegram_message_id"]:
            return
        try:
            self._call(
                "editMessageReplyMarkup",
                json={
                    "chat_id": self._chat_id,
                    "message_id": giveaway["telegram_message_id"],
                    "reply_markup": {"inline_keyboard": self._keyboard(giveaway)},
                },
            )
        except TelegramError as exc:  # в том числе «message is not modified»
            log.info("Кнопки раздачи %s не обновлены: %s", giveaway_id, exc)

    # --- результат забора и алерты ---

    def send_claim_result(self, claim: Row, result: ClaimResult) -> None:
        if not self.enabled:
            return
        language = self._db.get_language()
        outcome = t(CLAIM_LABELS[result.status], language)
        if result.error == "bot_not_connected":
            outcome += f": {t(PROBLEMS['offline'], language)}"
        elif result.error:
            outcome += f": {escape(error_text(result.error, language))}"
        self._send_quietly(f"<b>{escape(claim['title'])}</b>\n{escape(claim['display_name'])}: {outcome}")

    def alert_account(self, account: Row) -> None:
        """Предупредить о проблеме с аккаунтом, не чаще раза в 6 часов на каждую проблему."""
        status = account["asf_status"]
        if not self.enabled or status not in PROBLEMS:
            return
        if not self._cache.claim_alert(account["bot_name"], status):
            return
        panel = escape(self._panel_url) if self._panel_url else "/panel"
        language = self._db.get_language()
        problem, hint = t(PROBLEMS[status], language), t("Откройте веб-панель", language)
        text = f"⚠️ <b>{escape(account['display_name'])}</b>: {problem}.\n{hint}: {panel}"
        if not self._send_quietly(text):
            self._cache.release_alert(account["bot_name"], status)

    # --- нажатия кнопок ---

    def poll_once(self, claims: "ClaimService") -> None:
        """Один цикл long-polling. Offset сдвигается после обработки, поэтому сбой БД не теряет нажатие."""
        params = {
            "timeout": POLL_TIMEOUT,
            "offset": self._cache.get_tg_offset(),
            "allowed_updates": json.dumps(["callback_query"]),
        }
        updates = self._call("getUpdates", params=params, timeout=POLL_TIMEOUT + 10)
        for update in updates:
            self.handle_update(update, claims)
            self._cache.set_tg_offset(update["update_id"] + 1)

    def handle_update(self, update: dict[str, Any], claims: "ClaimService") -> None:
        query = update.get("callback_query") or {}
        chat = (query.get("message") or {}).get("chat") or {}
        if str(chat.get("id")) != str(self._chat_id):
            log.warning("Нажатие из чужого чата проигнорировано")
            return
        match = CALLBACK.fullmatch(query.get("data") or "")
        if not match:
            return
        action, target_id = match[1], int(match[2])
        if action == "confirm":
            rows, done = claims.confirm(target_id, "telegram"), "Поставлено в очередь"
            giveaway_id = rows[0]["giveaway_id"] if rows else None
        elif action == "confirm_all":
            rows, done, giveaway_id = claims.confirm_all(target_id, "telegram"), "Поставлено в очередь", target_id
        else:
            rows, done, giveaway_id = claims.skip_all(target_id), "Пропущено", target_id

        answer = t(done if rows else "Заявка уже обработана", self._db.get_language())
        try:
            self._call("answerCallbackQuery", json={"callback_query_id": query["id"], "text": answer})
        except TelegramError as exc:
            log.info("Не удалось ответить на нажатие: %s", exc)
        if giveaway_id is not None:
            self.refresh_buttons(giveaway_id)


def _giveaway_text(giveaway: Row, language: str) -> str:
    lines = [f"🎁 <b>{escape(giveaway['title'])}</b> ({giveaway['kind']})"]
    if giveaway["original_price"] is not None:
        price = f"{giveaway['original_price'] / 100:.2f} {giveaway['currency'] or ''}".rstrip()
        lines.append(f"{t('Цена до раздачи', language)}: {price}")
    if giveaway["ends_at"]:
        lines.append(f"{t('До', language)} {giveaway['ends_at']:%d.%m.%Y %H:%M} UTC")
    lines.append(escape(giveaway["url"]))
    if giveaway["claims"]:
        lines.append("")
        lines += [f"{escape(c['display_name'])}: {t(CLAIM_LABELS[c['status']], language)}" for c in giveaway["claims"]]
    return "\n".join(lines)
