# Steam Giveaways - Monitor & Auto-Claim

[English](#english) | [Русский](#русский)

---

## English

Tracks temporarily free (100% off) games and DLC on Steam, stores giveaway history in PostgreSQL, sends Telegram notifications, and claims free licenses to connected Steam accounts via ArchiSteamFarm - automatically or after confirmation in Telegram / the web panel.

> **Disclaimer.** Section 4.C of the Steam Subscriber Agreement restricts account automation. Test on a secondary account first if unsure. Auto-claiming can be disabled globally with `AUTO_CLAIM_ENABLED=false` or per account with mode `off`.

### Quick Start on VPS

Requires Docker and Docker Compose v2. Make sure the server can reach Telegram: `curl -sI https://api.telegram.org | head -1` should return an `HTTP/...` line.

```bash
git clone https://github.com/laf1337/steam-discount-parser.git && cd steam-discount-parser
cp .env.example .env && nano .env
docker compose up -d --build
```

Key variables in `.env`:

| Variable | Description |
|---|---|
| `API_KEY` | Key for the web panel and protected API endpoints (`openssl rand -hex 32`) |
| `ASF_IPC_PASSWORD` | Internal ArchiSteamFarm IPC password (`openssl rand -hex 32`) |
| `ASF_CRYPTKEY` | Encryption key for Steam credentials in ASF, 32+ chars (`openssl rand -hex 32`) |
| `TELEGRAM_TOKEN` | Bot token from [@BotFather](https://t.me/BotFather) |
| `TELEGRAM_CHAT_ID` | Your chat ID from [@userinfobot](https://t.me/userinfobot); press Start in your bot first |
| `PANEL_PUBLIC_URL` | Public panel URL for Telegram links, e.g. `https://steam.example.com/panel` |

All other settings have working defaults documented in `.env.example`. Two caveats:

- Do not change `ASF_CRYPTKEY` after adding Steam accounts, or ASF will not be able to decrypt saved credentials and accounts will need to be re-added.
- Set `POSTGRES_PASSWORD` before the first start and use the same password in `DATABASE_URL`.

Verify startup:

```bash
docker compose ps
curl http://127.0.0.1:8000/health
```

`{"status":"ok","db":"ok","redis":"ok","asf":"ok"}` means everything is up. If `asf-init` exited with an error, check `docker compose logs asf-init` (usually an empty `ASF_IPC_PASSWORD` or a short `ASF_CRYPTKEY`).

### Accessing the Panel

Port `8000` is bound to `127.0.0.1` only. Without a domain, open it over an SSH tunnel:

```bash
ssh -L 8000:127.0.0.1:8000 user@server
```

Then open <http://localhost:8000/panel>.

With a domain, put [Caddy](https://caddyserver.com/docs/install) in front for automatic HTTPS (`/etc/caddy/Caddyfile`):

```caddyfile
steam.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

Reload with `sudo systemctl reload caddy`. Never expose the panel over plain HTTP because Steam passwords are sent through it.

Read-only endpoints (`GET /giveaways`, `/games/...`, `/stats`, `/scans`) do not require `X-API-Key` and include bot names. To lock those down too, add [`basic_auth`](https://caddyserver.com/docs/caddyfile/directives/basic_auth) to your Caddy site block.

### Steam Accounts

The panel and Telegram notifications default to English; the `RU` / `EN` button in the top-right switches both at once.

1. Open `/panel`, log in with `API_KEY`, go to **Accounts**, and click **+ Add Steam account**.
2. Choose a claim mode and content types (only `game` is enabled by default since Steam will not grant DLC without the base game):
   - `auto` - claim immediately;
   - `confirm` - ask via Telegram inline buttons and the panel;
   - `off` - monitor only, do not claim.
3. If Steam requests a guard code, within a minute (or after clicking **Refresh ASF statuses**) the account card turns yellow and shows an input field. Mobile 2FA codes expire in ~30 seconds, so submit a fresh one.

Passwords and guard codes are forwarded straight to ArchiSteamFarm and are never stored in PostgreSQL, Redis, or logs. ASF keeps credentials and refresh tokens encrypted inside its own volume. Card farming is disabled and bots stay offline so they do not interrupt gaming sessions.

Automatic claiming makes one attempt per giveaway/account; failed claims can be retried from the panel.

### Architecture

| Container | Role |
|---|---|
| `api` | FastAPI REST API (`/docs`) and web panel (`/panel`) |
| `worker` | Scheduled scans (every 30 min), Redis task queue, Telegram notifications & button poller, ASF status watchdog (every 60 s) |
| `asf` | [ArchiSteamFarm](https://github.com/JustArchiNET/ArchiSteamFarm) - Steam login and license activation |
| `db` | PostgreSQL 16 (primary storage) |
| `redis` | Task queue, distributed locks, short-TTL read cache |
| `asf-init` | One-shot container generating ASF config files before `asf` starts |

Giveaways are collected from Steam Store Search and [GamerPower](https://www.gamerpower.com/), then verified via Steam `appdetails`. A giveaway is marked ended only after two consecutive missed scans; if one source fails during a scan, active giveaways are left untouched.

### API Examples

Interactive docs are served at `/docs`.

```bash
KEY="X-API-Key: your_key"; URL=http://127.0.0.1:8000

curl "$URL/giveaways?status=active&kind=game"
curl -X POST -H "$KEY" "$URL/scans"
curl -H "$KEY" "$URL/claims?status=pending_confirm"
curl -X POST -H "$KEY" "$URL/claims/41/confirm"
curl -X POST -H "$KEY" -H "Content-Type: application/json" -d '{"account_ids":[1]}' "$URL/giveaways/12/claim"
```

### Maintenance

```bash
docker compose logs -f worker                              # follow worker logs
git pull && docker compose up -d --build                   # update application
docker compose pull asf && docker compose up -d asf        # update ArchiSteamFarm
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > backup.sql
```

`docker compose down` preserves data. `docker compose down -v` wipes the database and saved Steam sessions.

### Development

Requires Python 3.12+. Tests run offline without Docker using an embedded PostgreSQL 16 dev dependency. To run against your own Postgres instance, set `TEST_DATABASE_URL` (tables will be wiped).

```bash
python -m venv .venv && . .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest
ruff check .
```

The original Selenium `gg.deals` parser is archived in `legacy/`.

---

## Русский

Сервис находит игры и DLC, которые временно стали бесплатными в Steam (скидка 100%), сохраняет историю в PostgreSQL, присылает уведомления в Telegram и добавляет их в библиотеки подключённых Steam-аккаунтов через ArchiSteamFarm - сразу или после подтверждения кнопкой в Telegram / веб-панели.

> **Риск.** Соглашение подписчика Steam (п. 4.C) ограничивает автоматизацию аккаунта. Сначала лучше проверить работу на дополнительном аккаунте. Весь автозабор выключается одной настройкой `AUTO_CLAIM_ENABLED=false`, отдельный аккаунт - режимом `off`.

### Запуск на VPS

Нужны Docker и Docker Compose v2. Проверьте, что сервер видит Telegram: `curl -sI https://api.telegram.org | head -1` должен вернуть строку `HTTP/...`.

```bash
git clone https://github.com/laf1337/steam-discount-parser.git && cd steam-discount-parser
cp .env.example .env && nano .env
docker compose up -d --build
```

Что заполнить в `.env`:

| Переменная | Что указать |
|---|---|
| `API_KEY` | ключ входа в панель и REST API, `openssl rand -hex 32` |
| `ASF_IPC_PASSWORD` | внутренний пароль ArchiSteamFarm, `openssl rand -hex 32` |
| `ASF_CRYPTKEY` | ключ шифрования паролей Steam, от 32 символов, `openssl rand -hex 32` |
| `TELEGRAM_TOKEN` | токен бота от [@BotFather](https://t.me/BotFather) |
| `TELEGRAM_CHAT_ID` | ваш ID, его покажет [@userinfobot](https://t.me/userinfobot); затем нажмите Start у своего бота |
| `PANEL_PUBLIC_URL` | адрес панели для ссылок в Telegram, например `https://steam.example.com/panel` |

Остальные настройки уже имеют рабочие значения и описаны в `.env.example`. Два предупреждения:

- `ASF_CRYPTKEY` нельзя менять после добавления аккаунтов: ASF не расшифрует сохранённые пароли, и аккаунты придётся добавить заново.
- `POSTGRES_PASSWORD` задаётся до первого запуска. Тот же пароль укажите в `DATABASE_URL`.

Проверка после запуска:

```bash
docker compose ps
curl http://127.0.0.1:8000/health
```

Ответ `{"status":"ok","db":"ok","redis":"ok","asf":"ok"}` означает, что всё работает. Если `asf-init` завершился с ошибкой, причину покажет `docker compose logs asf-init`: обычно это пустой `ASF_IPC_PASSWORD` или короткий `ASF_CRYPTKEY`.

### Доступ к панели

Порт `8000` открыт только на самом сервере. Без домена панель доступна через SSH-туннель:

```bash
ssh -L 8000:127.0.0.1:8000 user@server
```

Затем откройте <http://localhost:8000/panel>.

С доменом поставьте [Caddy](https://caddyserver.com/docs/install), он сам получит сертификат HTTPS (`/etc/caddy/Caddyfile`):

```caddyfile
steam.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

Затем `sudo systemctl reload caddy`. Не открывайте панель наружу по HTTP: через неё передаются пароли Steam.

Списки раздач, история и статистика (`GET /giveaways`, `/games/...`, `/stats`, `/scans`) доступны без ключа, и в них видны имена ботов. Чтобы закрыть и их, добавьте в блок сайта [`basic_auth`](https://caddyserver.com/docs/caddyfile/directives/basic_auth).

### Steam-аккаунты

По умолчанию панель и сообщения Telegram на английском. Кнопка `RU` / `EN` справа вверху меняет язык сразу в обоих местах.

1. Откройте `/panel`, введите `API_KEY`, перейдите в **Аккаунты** и нажмите **+ Добавить Steam-аккаунт**.
2. Выберите режим забора и типы. По умолчанию включены только игры: DLC без базовой игры Steam не выдаёт.
   - `auto` - забирать сразу;
   - `confirm` - спрашивать в Telegram и панели;
   - `off` - не забирать.
3. Если Steam запросит код, через минуту (или по кнопке **Обновить статусы ASF**) карточка станет жёлтой и в ней появится поле для кода. Код 2FA живёт около 30 секунд, вводите свежий.

Пароль и коды сразу уходят в ArchiSteamFarm и не попадают ни в базу, ни в Redis, ни в логи. ASF хранит пароль и токены в своём volume в зашифрованном виде. Фарм карточек отключён, аккаунт остаётся «не в сети».

Автоматически делается одна попытка на раздачу и аккаунт. Неудачную можно повторить кнопкой в панели.

### Как это устроено

| Контейнер | Роль |
|---|---|
| `api` | REST API (`/docs`) и панель (`/panel`) |
| `worker` | скан раз в 30 минут, очередь задач, Telegram, проверка аккаунтов раз в минуту |
| `asf` | [ArchiSteamFarm](https://github.com/JustArchiNET/ArchiSteamFarm): вход в Steam и получение лицензий |
| `db` | PostgreSQL 16, основное хранилище |
| `redis` | очередь, блокировки, кэш |
| `asf-init` | разовая подготовка настроек ASF перед его стартом |

Раздачи берутся из поиска Steam Store и [GamerPower](https://www.gamerpower.com/) и подтверждаются через `appdetails`. Раздача считается завершённой после двух сканов подряд без неё. Если один из источников не ответил, ничего не закрывается.

### Примеры API

Полное описание открывается на `/docs`.

```bash
KEY="X-API-Key: ваш_ключ"; URL=http://127.0.0.1:8000

curl "$URL/giveaways?status=active&kind=game"
curl -X POST -H "$KEY" "$URL/scans"
curl -H "$KEY" "$URL/claims?status=pending_confirm"
curl -X POST -H "$KEY" "$URL/claims/41/confirm"
curl -X POST -H "$KEY" -H "Content-Type: application/json" -d '{"account_ids":[1]}' "$URL/giveaways/12/claim"
```

### Обслуживание

```bash
docker compose logs -f worker                              # что делает сервис
git pull && docker compose up -d --build                   # обновление
docker compose pull asf && docker compose up -d asf        # обновление ArchiSteamFarm
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > backup.sql
```

`docker compose down` сохраняет данные. `docker compose down -v` удаляет базу и сохранённые входы в Steam.

### Разработка

Нужен Python 3.12+. Тесты работают без интернета и Docker: PostgreSQL 16 запускается из dev-зависимости. Чтобы взять свой сервер, задайте `TEST_DATABASE_URL` (база будет очищена).

```bash
python -m venv .venv && . .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest
ruff check .
```

Старый парсер `gg.deals` лежит в `legacy/`.
