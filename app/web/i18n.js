"use strict";

// Ключ - русский текст интерфейса. Полноту словарей проверяет tests/test_web.py
const EN = {
  "Раздачи Steam": "Steam Giveaways",
  "API-ключ": "API key",
  "Значение API_KEY из файла .env на сервере.": "The API_KEY value from the .env file on the server.",
  "Войти": "Log in",
  "Выйти": "Log out",
  "Разделы": "Sections",
  "Ожидают": "Pending",
  "Раздачи": "Giveaways",
  "Аккаунты": "Accounts",
  "Сканы и статистика": "Scans and stats",

  "Ожидают подтверждения": "Awaiting confirmation",
  "Забрать все": "Claim all",
  "Забрать": "Claim",
  "Пропустить": "Skip",
  "раздача уже завершилась": "giveaway has already ended",
  "Нет заявок. Они появятся, когда найдётся раздача для аккаунта в режиме confirm.":
    "Nothing to confirm. Claims appear here when a giveaway is found for an account in confirm mode.",
  "Поставлено в очередь": "Queued",
  "Пропущено": "Skipped",
  "В очереди: {n}": "Queued: {n}",
  "Не удалось подтвердить заявок: {n}": "Claims that could not be confirmed: {n}",

  "Состояние": "Status",
  "Активные": "Active",
  "Завершённые": "Ended",
  "Тип": "Type",
  "Все": "All",
  "Назад": "Previous",
  "Дальше": "Next",
  "{from}–{to} из {total}": "{from}–{to} of {total}",
  "Повторить": "Retry",
  "Подтвердить": "Confirm",
  "с {date}": "from {date}",
  "до {date}": "until {date}",
  "завершилась {date}": "ended {date}",
  "цена неизвестна": "price unknown",
  "Забрана": "Claimed",
  "Забрать на все аккаунты": "Claim on all accounts",
  "Забирать не на что: нет включённых аккаунтов без этой игры":
    "Nothing to claim: no enabled account is missing this game",
  "По этому фильтру раздач нет.": "No giveaways match this filter.",

  "Ожидает": "Pending",
  "В очереди": "Queued",
  "Забирается": "Claiming",
  "Забрано": "Claimed",
  "Уже есть": "Already owned",
  "Не удалось": "Failed",
  "аккаунт не подключён к Steam": "the account is not connected to Steam",
  "раздача закончилась раньше забора": "the giveaway ended before it could be claimed",
  "забор прерван перезапуском сервиса": "claiming was interrupted by a service restart",

  "Аккаунты Steam": "Steam accounts",
  "Обновить статусы ASF": "Refresh ASF statuses",
  "+ Добавить Steam-аккаунт": "+ Add a Steam account",
  "Имя бота": "Bot name",
  "Латиница, цифры, _ и -, до 32 символов": "Latin letters, digits, _ and -, up to 32 characters",
  "Название в панели": "Name in the panel",
  "Логин Steam": "Steam login",
  "Пароль Steam": "Steam password",
  "Передаётся в ASF и не сохраняется в этой базе": "Passed to ASF and never stored in this database",
  "Режим забора": "Claim mode",
  "Режим": "Mode",
  "Сразу (auto)": "Right away (auto)",
  "После подтверждения (confirm)": "After confirmation (confirm)",
  "Выкл (off)": "Off (off)",
  "Что забирать": "What to claim",
  "Добавить аккаунт": "Add account",
  "Включён": "Enabled",
  "Удалить": "Delete",
  "проверен {date}": "checked {date}",
  "Удалить аккаунт «{name}» из ASF вместе с историей его заявок?":
    "Delete the account “{name}” from ASF together with its claim history?",
  "Аккаунтов пока нет. Добавьте первый в форме ниже.": "No accounts yet. Add the first one in the form below.",
  "Аккаунт добавлен. Если Steam попросит код, поле появится в его карточке.":
    "Account added. If Steam asks for a code, a field for it will appear on the account card.",
  "Аккаунт удалён": "Account deleted",
  "Аккаунт включён": "Account enabled",
  "Аккаунт выключен": "Account disabled",
  "Режим сохранён": "Mode saved",
  "Типы сохранены": "Types saved",
  "Статусы обновлены": "Statuses refreshed",

  "Ждёт код 2FA": "Needs 2FA code",
  "Ждёт код Steam Guard": "Needs Steam Guard code",
  "Ждёт ввода": "Needs input",
  "Ошибка ASF": "ASF error",
  "Ещё не проверен": "Not checked yet",
  "Код из приложения Steam (2FA)": "Code from the Steam app (2FA)",
  "Код Steam Guard из письма": "Steam Guard code from the email",
  "PIN семейного просмотра": "Family View PIN",
  "Подтвердите вход в мобильном приложении Steam.": "Confirm the sign-in in the Steam mobile app.",
  "ASF ждёт: {type}. Такой ввод из панели не поддерживается.":
    "ASF is waiting for: {type}. The panel does not support this kind of input.",
  "Отправить": "Send",
  "Отправлено. Через несколько секунд статус обновится.": "Sent. The status will update in a few seconds.",

  "Запустить скан сейчас": "Run a scan now",
  "Скан поставлен в очередь": "Scan queued",
  "Статистика": "Statistics",
  "Последние сканы": "Recent scans",
  "Начало": "Started",
  "Статус": "Status",
  "Найдено": "Found",
  "Ошибка": "Error",
  "Успешно": "OK",
  "Сбой": "Failed",
  "Идёт": "Running",
  "{name}: работает": "{name}: up",
  "{name}: недоступен": "{name}: unavailable",
  "Забрано копий": "Copies claimed",
  "Сэкономлено": "Saved",
  "пока ничего": "nothing yet",
  "Средняя длительность раздачи": "Average giveaway length",
  "{n} ч": "{n} h",
  "Раздач по месяцам": "Giveaways by month",
  "нет данных": "no data",

  "Сервер не отвечает": "The server is not responding",
  "Ключ не подошёл": "Wrong key",
  "Ошибка {code}": "Error {code}",
};

// Сообщения сервера переводятся по частям: в них бывают подставленные значения
const EN_SERVER = {
  "Аккаунт с таким bot_name уже есть": "An account with this bot_name already exists",
  "Аккаунт не найден": "Account not found",
  "Заявка не найдена": "Claim not found",
  "Раздача не найдена": "Giveaway not found",
  "Раздач этой игры не было": "This game has never been given away",
  "Действие недоступно для статуса": "Action not available for status",
  "Неверный или отсутствующий X-API-Key": "Wrong or missing X-API-Key",
  "База данных или Redis недоступны": "The database or Redis is unavailable",
  "имя ASF зарезервировано": "the name ASF is reserved",
  "Недопустимое имя бота": "Invalid bot name",
  "Неизвестный тип ввода": "Unknown input type",
  "Код не должен содержать пробелов, переносов строк и управляющих символов":
    "The code must not contain spaces, line breaks or control characters",
  "ASF отклонил значение: проверьте код и его длину": "ASF rejected the value: check the code and its length",
  "ASF не смог зашифровать пароль": "ASF could not encrypt the password",
  "ASF отклонил ASF_IPC_PASSWORD": "ASF rejected ASF_IPC_PASSWORD",
  "ASF вернул неожиданный ответ": "ASF returned an unexpected response",
  "ASF вернул HTTP": "ASF returned HTTP",
  "ASF не выполнил запрос": "ASF did not complete the request",
  "ASF недоступен": "ASF is unavailable",
  "пустой ответ ASF": "empty response from ASF",
  "лицензия не выдана": "Steam did not grant the license",
  "ответ не является JSON": "the response is not JSON",
  "неожиданный формат раздачи": "unexpected giveaway format",
  "неожиданный формат ответа": "unexpected response format",
  "не удалось разобрать разметку выдачи": "could not parse the search results",
};

const LANG_KEY = "steam_giveaways_lang";
let lang = localStorage.getItem(LANG_KEY) === "ru" ? "ru" : "en";
const staticTexts = [];

function t(text, values = {}) {
  const template = lang === "en" ? EN[text] ?? text : text;
  return template.replace(/\{(\w+)\}/g, (match, name) => (name in values ? values[name] : match));
}

function serverText(text) {
  if (lang !== "en") return text;
  return Object.entries(EN_SERVER).reduce((result, [ru, en]) => result.replaceAll(ru, en), text);
}

const locale = () => (lang === "en" ? "en-US" : "ru-RU");

function applyLanguage() {
  if (!staticTexts.length) {
    const walker = document.createTreeWalker(document.documentElement, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const node = walker.currentNode;
      if (/[а-яё]/i.test(node.data)) staticTexts.push([node, node.data]);
    }
  }
  document.documentElement.lang = lang;
  for (const [node, text] of staticTexts) node.data = text.replace(text.trim(), () => t(text.trim()));
  document.querySelector("nav").setAttribute("aria-label", t("Разделы"));
  for (const button of document.querySelectorAll(".lang")) {
    button.textContent = lang === "en" ? "RU" : "EN";
    button.title = lang === "en" ? "Переключить на русский" : "Switch to English";
    button.setAttribute("aria-label", button.title);
  }
}

function setLanguage(value) {
  lang = value;
  localStorage.setItem(LANG_KEY, lang);
  applyLanguage();
}
