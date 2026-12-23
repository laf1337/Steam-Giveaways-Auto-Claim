"use strict";

const KEY = "steam_giveaways_api_key";
const PAGE_SIZE = 20;
const REFRESH_MS = 20000;

const CLAIM_BADGES = {
  pending_confirm: ["Ожидает", "warn"],
  queued: ["В очереди", ""],
  claiming: ["Забирается", ""],
  claimed: ["Забрано", "ok"],
  already_owned: ["Уже есть", "ok"],
  skipped: ["Пропущено", ""],
  failed: ["Не удалось", "bad"],
};
const ASF_BADGES = {
  online: ["Online", "ok"],
  needs_2fa: ["Ждёт код 2FA", "warn"],
  needs_steam_guard: ["Ждёт код Steam Guard", "warn"],
  needs_input: ["Ждёт ввода", "warn"],
  offline: ["Offline", "bad"],
  error: ["Ошибка ASF", "bad"],
  unknown: ["Ещё не проверен", ""],
};
const CLAIM_ERRORS = {
  bot_not_connected: "аккаунт не подключён к Steam",
  giveaway_ended: "раздача закончилась раньше забора",
  interrupted: "забор прерван перезапуском сервиса",
};
const INPUT_LABELS = {
  TwoFactorAuthentication: "Код из приложения Steam (2FA)",
  SteamGuard: "Код Steam Guard из письма",
  SteamParentalCode: "PIN семейного просмотра",
  Login: "Логин Steam",
  Password: "Пароль Steam",
};
const MODES = { auto: "Сразу (auto)", confirm: "После подтверждения (confirm)", off: "Выкл (off)" };
const KINDS = ["game", "dlc", "other"];
const SCAN_BADGES = { ok: ["Успешно", "ok"], failed: ["Сбой", "bad"], running: ["Идёт", "warn"] };

const $ = (id) => document.getElementById(id);
let tab = "pending";
let offset = 0;
let pendingClaims = [];
let toastTimer;
let langPickedAtLogin = false;

// Данные из Steam попадают на страницу только как текст, без innerHTML
function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((child) => child !== null && child !== undefined));
  return node;
}

const badge = ([text, tone]) => el("span", { className: `badge ${tone}` }, t(text));
const empty = (text) => el("p", { className: "empty" }, t(text));

function toast(text, failed = false) {
  const node = $("toast");
  node.textContent = text;
  node.className = failed ? "failed" : "";
  node.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { node.hidden = true; }, failed ? 8000 : 4000);
}

async function api(method, path, body) {
  let response;
  try {
    response = await fetch(path, {
      method,
      headers: {
        "X-API-Key": localStorage.getItem(KEY) || "",
        ...(body ? { "Content-Type": "application/json" } : {}),
      },
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new Error(t("Сервер не отвечает"));
  }
  const data = response.status === 204 ? null : await response.json().catch(() => null);
  if (response.status === 401) {
    showLogin(t("Ключ не подошёл"));
    throw new Error(t("Ключ не подошёл"));
  }
  // /health при 503 тоже возвращает полезное тело
  if (!response.ok && path !== "/health") {
    const detail = data && data.detail;
    throw new Error(serverText(Array.isArray(detail)
      ? detail.map((item) => `${item.loc.at(-1)}: ${item.msg}`).join("; ")
      : detail || t("Ошибка {code}", { code: response.status })));
  }
  return data;
}

function action(text, className, run) {
  const button = el("button", { type: "button", className }, t(text));
  button.addEventListener("click", () => perform(button, run));
  return button;
}

async function perform(button, run) {
  button.disabled = true;
  try {
    const message = await run();
    if (message) toast(t(message));
    await refresh();
  } catch (error) {
    toast(error.message, true);
  } finally {
    button.disabled = false;
  }
}

const formatDate = (value) => new Date(value).toLocaleString(locale(), { dateStyle: "medium", timeStyle: "short" });

function formatPrice(amount, currency) {
  if (amount === null) return t("цена неизвестна");
  return `${(amount / 100).toLocaleString(locale(), { minimumFractionDigits: 2 })} ${currency || ""}`.trim();
}

const steamLink = (item) =>
  el("a", { href: item.url, target: "_blank", rel: "noopener noreferrer", className: "title" }, item.title);

// --- Ожидают подтверждения ---

const confirmClaim = (id) => api("POST", `/claims/${id}/confirm?source=panel`);

async function loadPending() {
  const { items, total } = await api("GET", "/claims?status=pending_confirm&limit=100");
  pendingClaims = items;
  $("pending-count").textContent = total;
  $("pending-count").hidden = total === 0;
  $("confirm-all").hidden = items.length < 2;
  if (tab !== "pending") return;
  $("pending-list").replaceChildren(...(items.length ? items.map((claim) => el("article", { className: "item" },
    el("div", { className: "row" },
      el("div", { className: "grow" },
        steamLink(claim),
        el("div", { className: "meta" },
          `${claim.kind} · ${claim.display_name}${claim.giveaway_ended_at ? ` · ${t("раздача уже завершилась")}` : ""}`)),
      action("Забрать", "primary", async () => { await confirmClaim(claim.id); return "Поставлено в очередь"; }),
      action("Пропустить", "", async () => { await api("POST", `/claims/${claim.id}/skip`); return "Пропущено"; }),
    ))) : [empty("Нет заявок. Они появятся, когда найдётся раздача для аккаунта в режиме confirm.")]));
}

// --- Раздачи ---

function claimRow(claim) {
  const buttons = [];
  if (claim.status === "pending_confirm" || claim.status === "failed") {
    const text = claim.status === "failed" ? "Повторить" : "Подтвердить";
    buttons.push(action(text, "", async () => { await confirmClaim(claim.id); return "Поставлено в очередь"; }));
  }
  return el("div", { className: "row claim" },
    el("div", { className: "grow" }, claim.display_name,
      claim.last_error ? el("div", { className: "error-text meta" },
        t(CLAIM_ERRORS[claim.last_error] || serverText(claim.last_error))) : null),
    badge(CLAIM_BADGES[claim.status]), ...buttons);
}

async function loadGiveaways() {
  const query = new URLSearchParams({ status: $("filter-status").value, limit: PAGE_SIZE, offset });
  if ($("filter-kind").value) query.set("kind", $("filter-kind").value);
  const { items, total } = await api("GET", `/giveaways?${query}`);
  $("giveaway-list").replaceChildren(...(items.length ? items.map((item) => el("article", { className: "item" },
    el("div", { className: "row" },
      el("div", { className: "grow" },
        steamLink(item),
        el("div", { className: "meta" }, [
          item.kind,
          formatPrice(item.original_price, item.currency),
          t("с {date}", { date: formatDate(item.started_at) }),
          item.ended_at ? t("завершилась {date}", { date: formatDate(item.ended_at) })
            : item.ends_at ? t("до {date}", { date: formatDate(item.ends_at) }) : null,
        ].filter(Boolean).join(" · "))),
      item.claimed ? badge(["Забрана", "ok"]) : null,
      item.ended_at ? null : action("Забрать на все аккаунты", "", async () => {
        const { claim_ids: ids } = await api("POST", `/giveaways/${item.id}/claim?source=panel`);
        return ids.length ? t("В очереди: {n}", { n: ids.length })
          : "Забирать не на что: нет включённых аккаунтов без этой игры";
      })),
    ...item.claims.map(claimRow))) : [empty("По этому фильтру раздач нет.")]));
  $("page-info").textContent = total
    ? t("{from}–{to} из {total}", { from: offset + 1, to: offset + items.length, total }) : "";
  $("page-prev").disabled = offset === 0;
  $("page-next").disabled = offset + PAGE_SIZE >= total;
  document.querySelector(".pager").hidden = total <= PAGE_SIZE;
}

// --- Аккаунты ---

function inputForm(account) {
  const fallback = { needs_2fa: "TwoFactorAuthentication", needs_steam_guard: "SteamGuard" }[account.asf_status];
  const type = account.required_input || fallback;
  if (!INPUT_LABELS[type]) {
    return el("p", { className: "warn" }, type === "DeviceConfirmation"
      ? t("Подтвердите вход в мобильном приложении Steam.")
      : t("ASF ждёт: {type}. Такой ввод из панели не поддерживается.", { type }));
  }
  const field = el("input", {
    type: type === "Password" ? "password" : "text", autocomplete: "one-time-code", required: true, id: `code-${account.id}`,
  });
  const send = el("button", { className: "primary" }, t("Отправить"));
  const form = el("form", { className: "row" }, el("label", { htmlFor: field.id }, t(INPUT_LABELS[type])), field, send);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    perform(send, async () => {
      await api("POST", `/accounts/${account.id}/input`, { input_type: type, value: field.value.trim() });
      field.value = "";
      setTimeout(() => $("sync-accounts").click(), 6000);
      return "Отправлено. Через несколько секунд статус обновится.";
    });
  });
  return form;
}

function accountCard(account) {
  const patch = (changes, message) => async () => {
    await api("PATCH", `/accounts/${account.id}`, changes);
    return message;
  };
  const mode = el("select", {}, ...Object.entries(MODES).map(([value, text]) => el("option", { value }, t(text))));
  mode.value = account.claim_mode;
  mode.addEventListener("change", () => perform(mode, patch({ claim_mode: mode.value }, "Режим сохранён")));

  const kinds = KINDS.map((kind) => {
    const box = el("input", { type: "checkbox", checked: account.claim_kinds.includes(kind) });
    box.addEventListener("change", () => {
      const next = KINDS.filter((name) => (name === kind ? box.checked : account.claim_kinds.includes(name)));
      perform(box, patch({ claim_kinds: next }, "Типы сохранены"));
    });
    return el("label", { className: "check" }, box, kind);
  });

  const enabled = el("input", { type: "checkbox", checked: account.enabled });
  enabled.addEventListener("change", () =>
    perform(enabled, patch({ enabled: enabled.checked }, enabled.checked ? "Аккаунт включён" : "Аккаунт выключен")));

  return el("article", { className: "item" },
    el("div", { className: "row" },
      el("div", { className: "grow" },
        el("span", { className: "title" }, account.display_name),
        el("div", { className: "meta" }, account.bot_name,
          account.last_status_at ? ` · ${t("проверен {date}", { date: formatDate(account.last_status_at) })}` : "")),
      badge(ASF_BADGES[account.asf_status])),
    account.asf_status.startsWith("needs_") ? inputForm(account) : null,
    el("div", { className: "row" },
      el("label", { className: "check" }, enabled, t("Включён")),
      el("label", { className: "row" }, t("Режим"), mode),
      el("div", { className: "grow", role: "group", ariaLabel: t("Что забирать") }, ...kinds),
      action("Удалить", "danger", async () => {
        const question = t("Удалить аккаунт «{name}» из ASF вместе с историей его заявок?", { name: account.display_name });
        if (!confirm(question)) return null;
        await api("DELETE", `/accounts/${account.id}`);
        return "Аккаунт удалён";
      })));
}

async function loadAccounts() {
  const { items } = await api("GET", "/accounts");
  $("account-list").replaceChildren(...(items.length ? items.map(accountCard)
    : [empty("Аккаунтов пока нет. Добавьте первый в форме ниже.")]));
}

// --- Сканы и статистика ---

async function loadSystem() {
  const [health, scans, stats] = await Promise.all([api("GET", "/health"), api("GET", "/scans"), api("GET", "/stats")]);
  $("health").replaceChildren(...[["DB", health.db], ["Redis", health.redis], ["ASF", health.asf]].map(([name, state]) =>
    el("li", {}, badge(state === "ok" ? [t("{name}: работает", { name }), "ok"] : [t("{name}: недоступен", { name }), "bad"]))));

  const cards = [
    ["Забрано копий", String(stats.claimed_copies)],
    ["Сэкономлено", stats.saved.map((sum) => formatPrice(sum.amount, sum.currency)).join(", ") || t("пока ничего")],
    ["Средняя длительность раздачи", stats.average_duration_hours === null ? t("нет данных")
      : t("{n} ч", { n: stats.average_duration_hours.toFixed(1) })],
    ["Раздач по месяцам", stats.by_month.slice(0, 6).map((row) => `${row.month}: ${row.count}`).join(", ") || t("нет данных")],
  ];
  $("stats").replaceChildren(...cards.map(([name, value]) => el("div", {}, el("dt", {}, t(name)), el("dd", {}, value))));

  $("scan-rows").replaceChildren(...scans.items.map((scan) => el("tr", {},
    el("td", {}, formatDate(scan.started_at)),
    el("td", {}, badge(SCAN_BADGES[scan.status])),
    el("td", {}, scan.found_count === null ? "" : String(scan.found_count)),
    el("td", { className: scan.error ? "error-text" : "" }, serverText(scan.error || "")))));
}

// --- Навигация и вход ---

const LOADERS = { pending: null, giveaways: loadGiveaways, accounts: loadAccounts, system: loadSystem };

async function refresh() {
  await Promise.all([loadPending(), LOADERS[tab] && LOADERS[tab]()]);
}

function openTab(name) {
  tab = name;
  for (const button of document.querySelectorAll("nav button")) {
    if (button.dataset.tab === name) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
    $(button.dataset.tab).hidden = button.dataset.tab !== name;
  }
  refresh().catch((error) => toast(error.message, true));
}

function showLogin(message = "") {
  localStorage.removeItem(KEY);
  $("app").hidden = true;
  $("login").hidden = false;
  $("login-error").textContent = message;
  $("api-key").focus();
}

// Язык хранится на сервере: он общий для панели и Telegram
const saveLanguage = () => api("PATCH", "/settings", { language: lang });

async function showApp() {
  try {
    if (langPickedAtLogin) await saveLanguage();
    else setLanguage((await api("GET", "/settings")).language);
    langPickedAtLogin = false;
  } catch (error) {
    if (!localStorage.getItem(KEY)) return; // ключ не подошёл, уже показан вход
    toast(error.message, true);
  }
  $("login").hidden = true;
  $("app").hidden = false;
  openTab(tab);
}

// Автообновление не должно стирать то, что сейчас вводят или выбирают
function isEditing() {
  const active = document.activeElement;
  return Boolean(active && active.closest("#app main") && active.matches("input, select"))
    || [...document.querySelectorAll("#account-list form input")].some((field) => field.value);
}

document.addEventListener("DOMContentLoaded", () => {
  applyLanguage();
  $("login-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    localStorage.setItem(KEY, $("api-key").value.trim());
    try {
      await api("GET", "/accounts");
      $("api-key").value = "";
      showApp();
    } catch (error) {
      showLogin(error.message);
    }
  });
  $("logout").addEventListener("click", () => showLogin());
  for (const button of document.querySelectorAll(".lang")) {
    button.addEventListener("click", () => {
      setLanguage(lang === "en" ? "ru" : "en");
      $("login-error").textContent = "";
      if ($("app").hidden) langPickedAtLogin = true;
      else perform(button, async () => { await saveLanguage(); });
    });
  }
  for (const button of document.querySelectorAll("nav button")) {
    button.addEventListener("click", () => openTab(button.dataset.tab));
  }

  $("confirm-all").addEventListener("click", (event) => perform(event.target, async () => {
    const results = await Promise.allSettled(pendingClaims.map((claim) => confirmClaim(claim.id)));
    const failed = results.filter((result) => result.status === "rejected").length;
    if (failed) throw new Error(t("Не удалось подтвердить заявок: {n}", { n: failed }));
    return t("В очереди: {n}", { n: results.length });
  }));

  for (const id of ["filter-status", "filter-kind"]) {
    $(id).addEventListener("change", () => { offset = 0; openTab("giveaways"); });
  }
  $("page-prev").addEventListener("click", () => { offset = Math.max(0, offset - PAGE_SIZE); openTab("giveaways"); });
  $("page-next").addEventListener("click", () => { offset += PAGE_SIZE; openTab("giveaways"); });

  $("sync-accounts").addEventListener("click", (event) => perform(event.target, async () => {
    await api("POST", "/accounts/sync");
    return "Статусы обновлены";
  }));
  $("run-scan").addEventListener("click", (event) => perform(event.target, async () => {
    await api("POST", "/scans");
    return "Скан поставлен в очередь";
  }));
  $("account-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const form = event.target;
    perform(form.querySelector("button"), async () => {
      const data = new FormData(form);
      await api("POST", "/accounts", { ...Object.fromEntries(data), claim_kinds: data.getAll("claim_kinds") });
      form.reset();
      $("add-account").open = false;
      return "Аккаунт добавлен. Если Steam попросит код, поле появится в его карточке.";
    });
  });

  setInterval(() => {
    if (!$("app").hidden && !document.hidden && !isEditing()) refresh().catch(() => {});
  }, REFRESH_MS);

  if (localStorage.getItem(KEY)) showApp();
  else showLogin();
});
