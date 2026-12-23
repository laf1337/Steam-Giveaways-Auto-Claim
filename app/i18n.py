"""Английские тексты Telegram. Ключ - русский текст; полноту проверяет tests/test_web.py."""

EN = {
    "⏳ ждёт подтверждения": "⏳ awaiting confirmation",
    "🔄 в очереди на автозабор": "🔄 queued for auto-claim",
    "🔄 забирается": "🔄 claiming",
    "✅ добавлена в библиотеку": "✅ added to the library",
    "ℹ️ уже в библиотеке": "ℹ️ already in the library",
    "⏭ пропущено": "⏭ skipped",
    "❌ ошибка": "❌ failed",
    "требуется код 2FA": "a 2FA code is required",
    "требуется код Steam Guard": "a Steam Guard code is required",
    "Steam запрашивает дополнительные данные": "Steam is asking for additional input",
    "аккаунт не подключён к Steam": "the account is not connected to Steam",
    "ASF не отвечает или не знает этот аккаунт": "ASF is not responding or does not know this account",
    "✅ Забрать на все ожидающие": "✅ Claim on all pending accounts",
    "Выбрать аккаунты в панели": "Choose accounts in the panel",
    "❌ Пропустить": "❌ Skip",
    "Откройте веб-панель": "Open the web panel",
    "Поставлено в очередь": "Queued",
    "Пропущено": "Skipped",
    "Заявка уже обработана": "This claim has already been handled",
    "Цена до раздачи": "Price before the giveaway",
    "До": "Until",
}

# Ошибки забора переводятся по частям: в них бывают подставленные значения. Те же переводы есть в app/web/i18n.js
EN_ERRORS = {
    "ASF отклонил ASF_IPC_PASSWORD": "ASF rejected ASF_IPC_PASSWORD",
    "ASF вернул неожиданный ответ": "ASF returned an unexpected response",
    "ASF вернул HTTP": "ASF returned HTTP",
    "ASF не выполнил запрос": "ASF did not complete the request",
    "ASF недоступен": "ASF is unavailable",
    "пустой ответ ASF": "empty response from ASF",
    "лицензия не выдана": "Steam did not grant the license",
}


def t(text: str, language: str) -> str:
    return EN.get(text, text) if language == "en" else text


def error_text(text: str, language: str) -> str:
    if language == "en":
        for ru, en in EN_ERRORS.items():
            text = text.replace(ru, en)
    return text
