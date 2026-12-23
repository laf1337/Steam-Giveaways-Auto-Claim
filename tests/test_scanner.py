from datetime import UTC, datetime

import pytest
from conftest import giveaway

from app.sources.base import SourceError


def rows(db, query="SELECT * FROM giveaways ORDER BY id"):
    with db.pool.connection() as conn:
        return conn.execute(query).fetchall()


def test_new_giveaway_is_created_and_repeat_scan_updates_it(db, scanner, source):
    source.items = [giveaway(1, package_id=None)]
    scanner.run()
    first = rows(db)[0]
    assert (first["app_id"], first["package_id"], first["original_price"], first["currency"]) == (1, None, 1999, "USD")

    ends_at = datetime(2027, 1, 1, tzinfo=UTC)
    source.items = [giveaway(1, package_id=55, ends_at=ends_at, title="Новое имя")]
    scanner.run()
    [second] = rows(db)
    assert second["id"] == first["id"]
    assert second["last_seen_at"] > first["last_seen_at"]
    assert second["started_at"] == first["started_at"]
    assert (second["package_id"], second["ends_at"]) == (55, ends_at)  # пустые поля дозаполнены

    source.items = [giveaway(1, package_id=66)]
    scanner.run()
    assert rows(db)[0]["package_id"] == 55  # известное значение не перезаписывается
    scans = db.list_scans(10)
    assert [(s["status"], s["found_count"], s["error"]) for s in scans] == [("ok", 1, None)] * 3
    assert all(s["finished_at"] for s in scans)


def test_giveaway_closes_only_after_two_misses_in_a_row(db, scanner, source):
    source.items = [giveaway(1)]
    scanner.run()
    source.items = []
    scanner.run()
    [row] = rows(db)
    assert (row["missed_scans"], row["ended_at"]) == (1, None)

    source.items = [giveaway(1)]
    scanner.run()
    assert rows(db)[0]["missed_scans"] == 0  # счётчик сброшен, пропуски шли не подряд

    source.items = []
    scanner.run()
    assert rows(db)[0]["ended_at"] is None
    scanner.run()
    assert rows(db)[0]["ended_at"] is not None


@pytest.mark.parametrize("error", [SourceError("steam_store: HTTP 500"), RuntimeError("ошибка разбора")])
def test_source_failure_does_not_touch_giveaways(db, scanner, source, error):
    source.items = [giveaway(1)]
    scanner.run()
    before = rows(db)
    source.error = error
    scanner.run()
    scanner.run()
    assert rows(db) == before
    scan = db.list_scans(1)[0]
    assert (scan["status"], scan["error"]) == ("failed", str(error))
    assert scan["finished_at"]


def test_partial_failure_saves_found_but_closes_nothing(db, scanner, source):
    source.items = [giveaway(1)]
    scanner.run()
    source.items, source.partial_errors = [giveaway(2)], ["gamerpower: HTTP 500"]
    for _ in range(3):
        scanner.run()
    first, second = rows(db)
    assert (first["missed_scans"], first["ended_at"]) == (0, None)
    assert second["app_id"] == 2
    scan = db.list_scans(1)[0]
    assert (scan["status"], scan["error"]) == ("ok", "partial: gamerpower: HTTP 500")


def test_repeated_giveaway_creates_second_history_entry(db, scanner, source):
    source.items = [giveaway(1)]
    scanner.run()
    source.items = []
    scanner.run()
    scanner.run()
    source.items = [giveaway(1)]
    scanner.run()
    first, second = rows(db)
    assert first["ended_at"] is not None
    assert second["ended_at"] is None
    assert db.list_giveaways(app_id=1)[1] == 2


def test_tasks_are_queued_for_claims_and_notifications(db, scanner, source, add_account, tasks):
    add_account("auto_acc", claim_kinds=("game", "dlc"))
    source.items = [giveaway(1), giveaway(2, kind="dlc"), giveaway(3, kind="other")]
    scanner.run()
    # NOTIFY_KINDS=game: dlc уведомляет из-за заявки, other - нет
    assert tasks() == ["claim:1", "claim:2", "notify:1", "notify:2"]

    db.mark_notified(1, 500)
    db.finish_claim(1, "claimed", None, None)
    db.finish_claim(2, "failed", "x", None)
    scanner.run()
    assert tasks() == []  # раздача 2 уже без ожидающих заявок, а забор повторяет только человек


def test_busy_lock_skips_scan(db, cache, scanner, source, tasks):
    source.items = [giveaway(1)]
    with cache.lock("scan", 600) as acquired:
        assert acquired
        scanner.run()
    assert db.list_scans(10) == []
    scanner.run()
    assert len(db.list_scans(10)) == 1


def test_scan_resets_giveaway_cache(cache, scanner, source):
    cache.set_active({"limit": 20}, "старое")
    scanner.run()
    assert cache.get_active({"limit": 20}) is None
