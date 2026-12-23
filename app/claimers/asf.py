"""Клиент ArchiSteamFarm IPC API.

Значения enum сверены с исходниками ASF 7.0.0.12 (EFarmingPreferences, EUserInputType, ECryptoMethod).
"""

import logging
import re
import threading
import time
from collections.abc import Callable
from typing import Any, get_args

import httpx

from app.claimers.base import AccountLiveStatus, Claimer, ClaimerError, ClaimResult
from app.models import BOT_NAME_PATTERN, InputType

TIMEOUT_SECONDS = 20
ADDLICENSE_PAUSE_SECONDS = 2.0
REGISTER_PAUSE_SECONDS = 0.5
REGISTER_ATTEMPTS = 20
RAW_LIMIT = 500

CRYPTO_AES = 1
ONLINE_STATUS_OFFLINE = 0
# FarmingPausedByDefault (1) | FarmPriorityQueueOnly (8): ASF никогда не запускает игры
FARMING_DISABLED = 9

# ASF сериализует enum числом
INPUT_TYPES = {
    1: "Login",
    2: "Password",
    3: "SteamGuard",
    4: "SteamParentalCode",
    5: "TwoFactorAuthentication",
    6: "Cryptkey",
    7: "DeviceConfirmation",
    8: "QrCodeLogin",
}
INPUT_STATUSES = {"TwoFactorAuthentication": "needs_2fa", "SteamGuard": "needs_steam_guard"}

log = logging.getLogger(__name__)


class ASFClaimer(Claimer):
    def __init__(
        self,
        url: str,
        ipc_password: str,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = httpx.Client(
            base_url=url,
            headers={"Authentication": ipc_password},
            timeout=TIMEOUT_SECONDS,
            transport=transport,
        )
        self._sleep = sleep
        self._license_lock = threading.Lock()
        self._last_license = float("-inf")

    def ping(self) -> None:
        self._request("GET", "/Api/ASF", timeout=5)

    def add_bot(self, bot_name: str, login: str, password: str) -> None:
        _check_bot_name(bot_name)
        # Шифруем ключом ASF_CRYPTKEY, иначе пароль лежал бы в конфиге бота открытым текстом.
        # С этим же PasswordFormat ASF шифрует и refresh-токены.
        encrypted = self._request(
            "POST", "/Api/ASF/Encrypt", {"CryptoMethod": CRYPTO_AES, "StringToEncrypt": password}
        ).get("Result")
        if not encrypted:
            raise ClaimerError("ASF не смог зашифровать пароль")
        self._request(
            "POST",
            f"/Api/Bot/{bot_name}",
            {
                "BotConfig": {
                    "Enabled": True,
                    "SteamLogin": login,
                    "SteamPassword": encrypted,
                    "PasswordFormat": CRYPTO_AES,
                    "OnlineStatus": ONLINE_STATUS_OFFLINE,
                    "FarmingPreferences": FARMING_DISABLED,
                }
            },
        )
        self._wait_registered(bot_name)

    def _wait_registered(self, bot_name: str) -> None:
        """ASF регистрирует бота примерно через секунду после ответа; до этого бота нет в статусах и его не удалить."""
        for _ in range(REGISTER_ATTEMPTS):
            try:
                if bot_name in self.get_statuses():
                    return
            except ClaimerError:
                break  # конфиг уже сохранён: ошибка здесь не должна отменять добавление
            self._sleep(REGISTER_PAUSE_SECONDS)
        log.warning("Бот %s сохранён, но ASF его пока не зарегистрировал", bot_name)

    def start_bot(self, bot_name: str) -> None:
        _check_bot_name(bot_name)
        # Success=false здесь означает «уже запущен»
        self._request("POST", f"/Api/Bot/{bot_name}/Start", check_success=False)

    def stop_bot(self, bot_name: str) -> None:
        _check_bot_name(bot_name)
        self._request("POST", f"/Api/Bot/{bot_name}/Stop", check_success=False)

    def delete_bot(self, bot_name: str) -> None:
        _check_bot_name(bot_name)
        if bot_name in self.get_statuses():
            self._request("DELETE", f"/Api/Bot/{bot_name}")

    def submit_input(self, bot_name: str, input_type: str, value: str) -> None:
        _check_bot_name(bot_name)
        if input_type not in get_args(InputType):
            raise ValueError("Неизвестный тип ввода")
        # Пробел или перенос строки позволил бы дописать в команду свои аргументы
        if not value or len(value) > 256 or not value.isprintable() or any(char.isspace() for char in value):
            raise ValueError("Код не должен содержать пробелов, переносов строк и управляющих символов")
        if "Done" not in self._command(f"input {bot_name} {input_type} {value}"):
            raise ValueError("ASF отклонил значение: проверьте код и его длину")
        # После запроса кода ASF останавливает бота
        self.start_bot(bot_name)

    def get_statuses(self) -> dict[str, AccountLiveStatus]:
        result = self._request("GET", "/Api/Bot/ASF").get("Result") or {}
        return {name: _parse_status(bot) for name, bot in result.items()}

    def claim(self, bot_name: str, app_id: int, package_id: int | None) -> ClaimResult:
        _check_bot_name(bot_name)
        bots = self._request("GET", f"/Api/Bot/{bot_name}").get("Result") or {}
        if _parse_status(bots.get(bot_name) or {}).asf_status != "online":
            return ClaimResult("failed", error="bot_not_connected")
        if self._owns(bot_name, app_id):
            return ClaimResult("already_owned")

        targets = [f"sub/{package_id}"] if package_id else []
        targets.append(f"app/{app_id}")
        result = ClaimResult("failed")
        for target in targets:
            text = self._add_license(bot_name, target)
            result = _parse_license(text)
            if result.status == "claimed" and _granted_nothing(text) and not self._owns(bot_name, app_id):
                result = ClaimResult("failed", error="лицензия не выдана", raw_response=result.raw_response)
            # При лимите Steam вторая команда только ухудшит ситуацию
            if result.status != "failed" or "RateLimit" in text:
                break
        return result

    def _owns(self, bot_name: str, app_id: int) -> bool:
        text = self._command(f"owns {bot_name} app/{app_id}")
        return re.search(rf"Owned already: app/{app_id}\b", text, re.IGNORECASE) is not None

    def _add_license(self, bot_name: str, target: str) -> str:
        with self._license_lock:
            wait = self._last_license + ADDLICENSE_PAUSE_SECONDS - time.monotonic()
            if wait > 0:
                self._sleep(wait)
            try:
                return self._command(f"addlicense {bot_name} {target}")
            finally:
                self._last_license = time.monotonic()

    def _command(self, command: str) -> str:
        return str(self._request("POST", "/Api/Command", {"Command": command}).get("Result") or "")

    def _request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        check_success: bool = True,
        timeout: float = TIMEOUT_SECONDS,
    ) -> dict[str, Any]:
        # В текст ошибок не попадает ни тело запроса, ни ответ целиком: там могут быть пароль и коды
        try:
            response = self._client.request(method, path, json=body, timeout=timeout)
        except httpx.HTTPError as exc:
            raise ClaimerError(f"ASF недоступен: {type(exc).__name__}") from None
        if response.status_code in (401, 403):
            raise ClaimerError("ASF отклонил ASF_IPC_PASSWORD")
        if response.status_code != 200:
            raise ClaimerError(f"ASF вернул HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if not isinstance(payload, dict):
            raise ClaimerError("ASF вернул неожиданный ответ")
        if check_success and not payload.get("Success"):
            raise ClaimerError("ASF не выполнил запрос")
        return payload


def _check_bot_name(bot_name: str) -> None:
    if not re.fullmatch(BOT_NAME_PATTERN, bot_name) or bot_name.upper() == "ASF":
        raise ValueError("Недопустимое имя бота")


def _parse_status(bot: dict[str, Any]) -> AccountLiveStatus:
    if bot.get("IsConnectedAndLoggedOn") is True:
        return AccountLiveStatus("online")
    raw = bot.get("RequiredInput")
    if raw in (None, "", 0, "0", "None"):
        return AccountLiveStatus("offline")
    required = INPUT_TYPES.get(raw, str(raw))
    return AccountLiveStatus(INPUT_STATUSES.get(required, "needs_input"), required)


def _parse_license(text: str) -> ClaimResult:
    raw = text.strip()[:RAW_LIMIT]
    # Формат ASF: "<bot> ID: sub/1 | Status: Fail/AlreadyPurchased". Имя бота отбрасываем: оно может быть любым
    match = re.search(r"Status:\s*([^|\r\n]+)", text)
    status = match[1].strip() if match else re.sub(r"^\s*<[^>]*>", "", text).strip()
    if re.search(r"Already(Owned|Purchased)", status):
        return ClaimResult("already_owned", raw_response=raw)
    if re.search(r"\b(OK|Success)\b", status):
        return ClaimResult("claimed", raw_response=raw)
    return ClaimResult("failed", error=status[:RAW_LIMIT] or "пустой ответ ASF", raw_response=raw)


def _granted_nothing(text: str) -> bool:
    """Для app/ ASF отвечает OK, даже если ничего не выдал; список выданного идёт в Items."""
    items = re.search(r"Items:\s*(.*)", text)
    return "Status:" not in text or (items is not None and not re.search(r"(app|sub)/\d", items[1]))
