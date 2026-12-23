CREATE TABLE IF NOT EXISTS games (
    app_id      BIGINT PRIMARY KEY,
    title       TEXT NOT NULL,
    kind        TEXT NOT NULL CHECK (kind IN ('game', 'dlc', 'other')),
    url         TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS giveaways (
    id                  BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    app_id              BIGINT NOT NULL REFERENCES games(app_id),
    package_id          BIGINT,
    original_price      INTEGER CHECK (original_price >= 0),
    currency            CHAR(3),
    started_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    ends_at             TIMESTAMPTZ,            -- обещанный конец, если известен
    ended_at            TIMESTAMPTZ,            -- реальный конец, NULL = активна
    missed_scans        INTEGER NOT NULL DEFAULT 0,
    notified_at         TIMESTAMPTZ,            -- NULL = уведомление ещё не отправлено
    telegram_message_id BIGINT,                 -- id сообщения в Telegram (для обновления кнопок)
    manual_claimed_at   TIMESTAMPTZ             -- ручная отметка через POST /giveaways/{id}/claimed
);

-- у одной игры не более одной активной раздачи одновременно
CREATE UNIQUE INDEX IF NOT EXISTS giveaways_one_active
    ON giveaways (app_id) WHERE ended_at IS NULL;

CREATE INDEX IF NOT EXISTS giveaways_history
    ON giveaways (app_id, started_at DESC);

-- метаданные и настройки подключённых Steam-аккаунтов (пароли и токены в БД НЕ хранятся!)
CREATE TABLE IF NOT EXISTS steam_accounts (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    bot_name        TEXT NOT NULL UNIQUE CHECK (bot_name ~ '^[A-Za-z0-9_-]{1,32}$' AND upper(bot_name) <> 'ASF'),
    display_name    TEXT NOT NULL,
    enabled         BOOLEAN NOT NULL DEFAULT true,
    claim_mode      TEXT NOT NULL DEFAULT 'auto'
                    CHECK (claim_mode IN ('auto', 'confirm', 'off')),
    claim_kinds     TEXT[] NOT NULL DEFAULT ARRAY['game']::TEXT[]
                    CHECK (claim_kinds <@ ARRAY['game', 'dlc', 'other']::TEXT[]),
    asf_status      TEXT NOT NULL DEFAULT 'unknown'
                    CHECK (asf_status IN ('online', 'offline', 'needs_2fa', 'needs_steam_guard', 'needs_input', 'error', 'unknown')),
    required_input  TEXT,
    last_status_at  TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- статус забора каждой раздачи на каждый конкретный Steam-аккаунт
CREATE TABLE IF NOT EXISTS giveaway_claims (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    giveaway_id     BIGINT NOT NULL REFERENCES giveaways(id) ON DELETE CASCADE,
    account_id      BIGINT NOT NULL REFERENCES steam_accounts(id) ON DELETE CASCADE,
    status          TEXT NOT NULL
                    CHECK (status IN ('pending_confirm', 'queued', 'claiming', 'claimed', 'already_owned', 'skipped', 'failed')),
    trigger_source  TEXT NOT NULL
                    CHECK (trigger_source IN ('auto', 'telegram', 'panel', 'api')),
    attempts        INTEGER NOT NULL DEFAULT 0,
    last_error      TEXT,
    raw_response    TEXT,
    claimed_at      TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (giveaway_id, account_id)
);

CREATE INDEX IF NOT EXISTS giveaway_claims_status_idx
    ON giveaway_claims (status);

CREATE INDEX IF NOT EXISTS giveaway_claims_giveaway_idx
    ON giveaway_claims (giveaway_id);

CREATE TABLE IF NOT EXISTS scans (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    started_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at  TIMESTAMPTZ,
    status       TEXT NOT NULL DEFAULT 'running'
                 CHECK (status IN ('running', 'ok', 'failed')),
    found_count  INTEGER,
    error        TEXT
);

-- настройки, которые меняются из панели (language: en или ru)
CREATE TABLE IF NOT EXISTS app_settings (
    key    TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);
