"""PostgreSQL: пул соединений и все SQL-запросы. Только параметры psycopg, без склейки строк."""

from pathlib import Path
from typing import Any

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.sources.base import FoundGiveaway

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "sql" / "schema.sql"

Row = dict[str, Any]


class Database:
    def __init__(self, dsn: str) -> None:
        self.pool = ConnectionPool(
            dsn,
            min_size=1,
            max_size=10,
            timeout=5,
            open=False,
            check=ConnectionPool.check_connection,
            kwargs={"row_factory": dict_row, "options": "-c timezone=UTC"},
        )

    def open(self) -> None:
        self.pool.open(wait=True, timeout=30)

    def close(self) -> None:
        self.pool.close()

    def ping(self) -> None:
        with self.pool.connection(timeout=3) as conn:
            conn.execute("SELECT 1")

    def init_db(self) -> None:
        with self.pool.connection() as conn:
            conn.execute(SCHEMA_PATH.read_text(encoding="utf-8"))

    def _all(self, query: str, params: Any = None) -> list[Row]:
        with self.pool.connection() as conn:
            return conn.execute(query, params).fetchall()

    def _one(self, query: str, params: Any = None) -> Row | None:
        with self.pool.connection() as conn:
            return conn.execute(query, params).fetchone()

    def _run(self, query: str, params: Any = None) -> int:
        with self.pool.connection() as conn:
            return conn.execute(query, params).rowcount

    # --- настройки ---

    def get_language(self) -> str:
        row = self._one("SELECT value FROM app_settings WHERE key = 'language'")
        return row["value"] if row else "en"

    def set_language(self, language: str) -> None:
        self._run(
            "INSERT INTO app_settings (key, value) VALUES ('language', %s)"
            " ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
            (language,),
        )

    # --- сканы ---

    def start_scan(self) -> int:
        return self._one("INSERT INTO scans DEFAULT VALUES RETURNING id")["id"]

    def finish_scan(self, scan_id: int, status: str, found_count: int | None, error: str | None) -> None:
        self._run(
            "UPDATE scans SET status = %s, found_count = %s, error = %s, finished_at = now() WHERE id = %s",
            (status, found_count, error, scan_id),
        )

    def list_scans(self, limit: int) -> list[Row]:
        return self._all("SELECT * FROM scans ORDER BY id DESC LIMIT %s", (limit,))

    def seconds_since_last_ok_scan(self) -> float | None:
        row = self._one(
            "SELECT EXTRACT(EPOCH FROM now() - max(started_at))::float8 AS age FROM scans WHERE status = 'ok'"
        )
        return row["age"]

    def apply_scan(self, items: list[FoundGiveaway], *, close_missing: bool, auto_claim: bool) -> None:
        """Сохранить результат скана одной транзакцией."""
        with self.pool.connection() as conn:
            for item in items:
                conn.execute(
                    """
                    INSERT INTO games (app_id, title, kind, url) VALUES (%s, %s, %s, %s)
                    ON CONFLICT (app_id) DO UPDATE
                        SET title = EXCLUDED.title, kind = EXCLUDED.kind, url = EXCLUDED.url
                    """,
                    (item.app_id, item.title, item.kind, item.url),
                )
                conn.execute(
                    """
                    INSERT INTO giveaways (app_id, package_id, original_price, currency, ends_at)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (app_id) WHERE ended_at IS NULL DO UPDATE
                        SET last_seen_at = now(),
                            missed_scans = 0,
                            package_id = COALESCE(giveaways.package_id, EXCLUDED.package_id),
                            ends_at = COALESCE(giveaways.ends_at, EXCLUDED.ends_at)
                    """,
                    (item.app_id, item.package_id, item.original_price, item.currency, item.ends_at),
                )
            if close_missing:
                conn.execute(
                    """
                    UPDATE giveaways
                    SET missed_scans = missed_scans + 1,
                        ended_at = CASE WHEN missed_scans + 1 >= 2 THEN now() END
                    WHERE ended_at IS NULL AND app_id <> ALL(%s::bigint[])
                    """,
                    ([item.app_id for item in items],),
                )
            if auto_claim:
                conn.execute(
                    """
                    INSERT INTO giveaway_claims (giveaway_id, account_id, status, trigger_source)
                    SELECT g.id, a.id,
                           CASE a.claim_mode WHEN 'auto' THEN 'queued' ELSE 'pending_confirm' END, 'auto'
                    FROM giveaways g
                    JOIN games ga ON ga.app_id = g.app_id
                    JOIN steam_accounts a ON ga.kind = ANY(a.claim_kinds)
                    WHERE g.ended_at IS NULL AND a.enabled AND a.claim_mode IN ('auto', 'confirm')
                    ON CONFLICT (giveaway_id, account_id) DO NOTHING
                    """
                )

    def queued_claim_ids(self) -> list[int]:
        rows = self._all(
            """
            SELECT c.id FROM giveaway_claims c JOIN giveaways g ON g.id = c.giveaway_id
            WHERE c.status = 'queued' AND g.ended_at IS NULL ORDER BY c.id
            """
        )
        return [row["id"] for row in rows]

    def unnotified_giveaway_ids(self, notify_kinds: list[str]) -> list[int]:
        rows = self._all(
            """
            SELECT g.id FROM giveaways g JOIN games ga ON ga.app_id = g.app_id
            WHERE g.ended_at IS NULL AND g.notified_at IS NULL
              AND (ga.kind = ANY(%s::text[]) OR EXISTS (
                    SELECT 1 FROM giveaway_claims c
                    WHERE c.giveaway_id = g.id AND c.status IN ('pending_confirm', 'queued')))
            ORDER BY g.id
            """,
            (notify_kinds,),
        )
        return [row["id"] for row in rows]

    def recover_interrupted(self) -> None:
        """Закрыть то, что осталось незавершённым после падения воркера (воркер всегда один)."""
        self._run(
            """
            UPDATE giveaway_claims SET status = 'failed', last_error = 'interrupted', updated_at = now()
            WHERE status = 'claiming'
            """
        )
        self._run(
            "UPDATE scans SET status = 'failed', error = 'interrupted', finished_at = now() WHERE status = 'running'"
        )

    # --- раздачи ---

    def list_giveaways(
        self,
        *,
        giveaway_id: int | None = None,
        app_id: int | None = None,
        status: str | None = None,
        kind: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> tuple[list[Row], int]:
        params = {
            "id": giveaway_id,
            "app_id": app_id,
            "status": status,
            "kind": kind,
            "limit": limit,
            "offset": offset,
        }
        with self.pool.connection() as conn:
            items = conn.execute(
                """
                SELECT g.*, ga.title, ga.kind, ga.url, cl.claims,
                       (g.manual_claimed_at IS NOT NULL OR cl.any_claimed) AS claimed
                FROM giveaways g
                JOIN games ga ON ga.app_id = g.app_id
                CROSS JOIN LATERAL (
                    SELECT COALESCE(json_agg(json_build_object(
                               'id', c.id, 'account_id', a.id, 'bot_name', a.bot_name,
                               'display_name', a.display_name, 'status', c.status,
                               'claimed_at', c.claimed_at, 'last_error', c.last_error
                           ) ORDER BY a.id), '[]') AS claims,
                           COALESCE(bool_or(c.status IN ('claimed', 'already_owned')), false) AS any_claimed
                    FROM giveaway_claims c JOIN steam_accounts a ON a.id = c.account_id
                    WHERE c.giveaway_id = g.id
                ) cl
                WHERE (%(id)s::bigint IS NULL OR g.id = %(id)s)
                  AND (%(app_id)s::bigint IS NULL OR g.app_id = %(app_id)s)
                  AND (%(status)s::text IS NULL OR (%(status)s::text = 'active') = (g.ended_at IS NULL))
                  AND (%(kind)s::text IS NULL OR ga.kind = %(kind)s)
                ORDER BY g.started_at DESC, g.id DESC
                LIMIT %(limit)s::bigint OFFSET %(offset)s::bigint
                """,
                params,
            ).fetchall()
            total = conn.execute(
                """
                SELECT count(*) AS total FROM giveaways g JOIN games ga ON ga.app_id = g.app_id
                WHERE (%(id)s::bigint IS NULL OR g.id = %(id)s)
                  AND (%(app_id)s::bigint IS NULL OR g.app_id = %(app_id)s)
                  AND (%(status)s::text IS NULL OR (%(status)s::text = 'active') = (g.ended_at IS NULL))
                  AND (%(kind)s::text IS NULL OR ga.kind = %(kind)s)
                """,
                params,
            ).fetchone()["total"]
        return items, total

    def get_giveaway(self, giveaway_id: int) -> Row | None:
        items, _ = self.list_giveaways(giveaway_id=giveaway_id)
        return items[0] if items else None

    def mark_notified(self, giveaway_id: int, message_id: int) -> None:
        self._run(
            "UPDATE giveaways SET notified_at = now(), telegram_message_id = %s WHERE id = %s",
            (message_id, giveaway_id),
        )

    def mark_manual_claimed(self, giveaway_id: int) -> bool:
        return bool(
            self._run(
                "UPDATE giveaways SET manual_claimed_at = COALESCE(manual_claimed_at, now()) WHERE id = %s",
                (giveaway_id,),
            )
        )

    def stats(self) -> Row:
        # Копия = успешный забор на аккаунт; ручная отметка без таких заборов считается одной копией
        with self.pool.connection() as conn:
            by_month = conn.execute(
                "SELECT to_char(started_at, 'YYYY-MM') AS month, count(*) FROM giveaways GROUP BY 1 ORDER BY 1 DESC"
            ).fetchall()
            totals = conn.execute(
                """
                SELECT g.currency, sum(g.original_price * c.copies)::bigint AS amount, sum(c.copies)::bigint AS copies
                FROM giveaways g
                CROSS JOIN LATERAL (
                    SELECT GREATEST(count(*), (g.manual_claimed_at IS NOT NULL)::int) AS copies
                    FROM giveaway_claims WHERE giveaway_id = g.id AND status = 'claimed'
                ) c
                WHERE c.copies > 0 GROUP BY g.currency ORDER BY g.currency
                """
            ).fetchall()
            duration = conn.execute(
                """
                SELECT (EXTRACT(EPOCH FROM avg(ended_at - started_at)) / 3600)::float8 AS hours
                FROM giveaways WHERE ended_at IS NOT NULL
                """
            ).fetchone()["hours"]
        return {
            "by_month": by_month,
            "saved": [row for row in totals if row["currency"] and row["amount"] is not None],
            "average_duration_hours": duration,
            "claimed_copies": sum(row["copies"] for row in totals),
        }

    # --- заявки на забор ---

    def list_claims(
        self,
        *,
        claim_id: int | None = None,
        status: str | None = None,
        account_id: int | None = None,
        giveaway_id: int | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> tuple[list[Row], int]:
        params = {
            "id": claim_id,
            "status": status,
            "account_id": account_id,
            "giveaway_id": giveaway_id,
            "limit": limit,
            "offset": offset,
        }
        with self.pool.connection() as conn:
            items = conn.execute(
                """
                SELECT c.*, g.app_id, g.package_id, g.ended_at AS giveaway_ended_at,
                       ga.title, ga.kind, ga.url, a.bot_name, a.display_name, a.enabled AS account_enabled
                FROM giveaway_claims c
                JOIN giveaways g ON g.id = c.giveaway_id
                JOIN games ga ON ga.app_id = g.app_id
                JOIN steam_accounts a ON a.id = c.account_id
                WHERE (%(id)s::bigint IS NULL OR c.id = %(id)s)
                  AND (%(status)s::text IS NULL OR c.status = %(status)s)
                  AND (%(account_id)s::bigint IS NULL OR c.account_id = %(account_id)s)
                  AND (%(giveaway_id)s::bigint IS NULL OR c.giveaway_id = %(giveaway_id)s)
                ORDER BY c.id DESC
                LIMIT %(limit)s::bigint OFFSET %(offset)s::bigint
                """,
                params,
            ).fetchall()
            total = conn.execute(
                """
                SELECT count(*) AS total FROM giveaway_claims c
                WHERE (%(id)s::bigint IS NULL OR c.id = %(id)s)
                  AND (%(status)s::text IS NULL OR c.status = %(status)s)
                  AND (%(account_id)s::bigint IS NULL OR c.account_id = %(account_id)s)
                  AND (%(giveaway_id)s::bigint IS NULL OR c.giveaway_id = %(giveaway_id)s)
                """,
                params,
            ).fetchone()["total"]
        return items, total

    def get_claim(self, claim_id: int) -> Row | None:
        items, _ = self.list_claims(claim_id=claim_id)
        return items[0] if items else None

    def transition_claims(
        self,
        to_status: str,
        from_statuses: list[str],
        *,
        claim_id: int | None = None,
        giveaway_id: int | None = None,
        trigger: str | None = None,
        error: str | None = None,
    ) -> list[Row]:
        """Атомарно сменить статус заявок. Возвращает только реально изменённые строки."""
        return self._all(
            """
            UPDATE giveaway_claims
            SET status = %(to)s, trigger_source = COALESCE(%(trigger)s, trigger_source),
                last_error = %(error)s, updated_at = now()
            WHERE (id = %(claim_id)s::bigint OR giveaway_id = %(giveaway_id)s::bigint)
              AND status = ANY(%(from)s::text[])
            RETURNING id, giveaway_id
            """,
            {
                "to": to_status,
                "from": from_statuses,
                "claim_id": claim_id,
                "giveaway_id": giveaway_id,
                "trigger": trigger,
                "error": error,
            },
        )

    def start_claim(self, claim_id: int) -> bool:
        """queued -> claiming. False, если заявку уже взяли или обработали."""
        return bool(
            self._run(
                """
                UPDATE giveaway_claims SET status = 'claiming', attempts = attempts + 1, updated_at = now()
                WHERE id = %s AND status = 'queued'
                """,
                (claim_id,),
            )
        )

    def finish_claim(self, claim_id: int, status: str, error: str | None, raw_response: str | None) -> None:
        self._run(
            """
            UPDATE giveaway_claims
            SET status = %(status)s, last_error = %(error)s, raw_response = %(raw)s, updated_at = now(),
                claimed_at = CASE WHEN %(status)s = 'claimed' THEN now() ELSE claimed_at END
            WHERE id = %(id)s
            """,
            {"id": claim_id, "status": status, "error": error, "raw": raw_response},
        )

    def request_claims(self, giveaway_id: int, account_ids: list[int] | None, trigger: str) -> list[int]:
        """Поставить раздачу в забор вручную; уже забранные и выполняющиеся заявки не трогаем."""
        rows = self._all(
            """
            INSERT INTO giveaway_claims AS c (giveaway_id, account_id, status, trigger_source)
            SELECT %(giveaway_id)s, a.id, 'queued', %(trigger)s FROM steam_accounts a
            WHERE CASE WHEN %(ids)s::bigint[] IS NULL THEN a.enabled ELSE a.id = ANY(%(ids)s::bigint[]) END
            ON CONFLICT (giveaway_id, account_id) DO UPDATE
                SET status = 'queued', trigger_source = EXCLUDED.trigger_source, last_error = NULL, updated_at = now()
                WHERE c.status IN ('pending_confirm', 'queued', 'skipped', 'failed')
            RETURNING c.id
            """,
            {"giveaway_id": giveaway_id, "ids": account_ids, "trigger": trigger},
        )
        return [row["id"] for row in rows]

    # --- аккаунты ---

    def list_accounts(self) -> list[Row]:
        return self._all("SELECT * FROM steam_accounts ORDER BY id")

    def get_account(self, account_id: int) -> Row | None:
        return self._one("SELECT * FROM steam_accounts WHERE id = %s", (account_id,))

    def create_account(self, bot_name: str, display_name: str, claim_mode: str, claim_kinds: list[str]) -> Row | None:
        """None, если имя занято. Регистр не учитываем: ASF может считать такие имена одним ботом."""
        return self._one(
            """
            INSERT INTO steam_accounts (bot_name, display_name, claim_mode, claim_kinds)
            SELECT %(bot)s, %(display)s, %(mode)s, %(kinds)s::text[]
            WHERE NOT EXISTS (SELECT 1 FROM steam_accounts WHERE lower(bot_name) = lower(%(bot)s))
            ON CONFLICT (bot_name) DO NOTHING
            RETURNING *
            """,
            {"bot": bot_name, "display": display_name, "mode": claim_mode, "kinds": claim_kinds},
        )

    def update_account(
        self,
        account_id: int,
        *,
        display_name: str | None = None,
        enabled: bool | None = None,
        claim_mode: str | None = None,
        claim_kinds: list[str] | None = None,
    ) -> Row | None:
        return self._one(
            """
            UPDATE steam_accounts
            SET display_name = COALESCE(%s, display_name),
                enabled = COALESCE(%s, enabled),
                claim_mode = COALESCE(%s, claim_mode),
                claim_kinds = COALESCE(%s::text[], claim_kinds),
                updated_at = now()
            WHERE id = %s RETURNING *
            """,
            (display_name, enabled, claim_mode, claim_kinds, account_id),
        )

    def set_account_status(self, account_id: int, asf_status: str, required_input: str | None) -> None:
        self._run(
            """
            UPDATE steam_accounts SET asf_status = %s, required_input = %s, last_status_at = now() WHERE id = %s
            """,
            (asf_status, required_input, account_id),
        )

    def delete_account(self, account_id: int) -> None:
        self._run("DELETE FROM steam_accounts WHERE id = %s", (account_id,))
