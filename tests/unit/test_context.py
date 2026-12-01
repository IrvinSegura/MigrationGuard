from __future__ import annotations

from pathlib import Path

import pytest

from migrationguard.analysis.context import AnalysisContext
from migrationguard.analysis.locks import LockLevel
from migrationguard.parsing.parser import parse
from migrationguard.sources.base import MigrationUnit


def _walk(sql: str, *, transactional: bool = False) -> AnalysisContext:
    unit = MigrationUnit(id="t", source_file=Path("t.sql"), sql=sql, transactional=transactional)
    ctx = AnalysisContext(pg_version=17, unit=unit, in_transaction=transactional)
    for stmt in parse(sql):
        ctx.apply(stmt)
    return ctx


def test_tracks_open_transaction() -> None:
    assert _walk("BEGIN; SELECT 1;").in_transaction
    assert not _walk("BEGIN; SELECT 1; COMMIT;").in_transaction
    assert not _walk("START TRANSACTION; ROLLBACK;").in_transaction


def test_tracks_created_tables_with_and_without_schema() -> None:
    ctx = _walk("CREATE TABLE a (id int); CREATE TABLE app.b (id int); CREATE TABLE c AS SELECT 1;")

    assert ctx.created_tables == {"a", "app.b", "c"}
    assert ctx.is_new("app.a")  # Unqualified creation matches a qualified reference.
    assert not ctx.is_new("prices")


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("SET lock_timeout = '5s';", True),
        ("SET lock_timeout TO 5000;", True),
        ("SET SESSION lock_timeout = '1min';", True),
        ("SET lock_timeout = 0;", False),
        ("SET lock_timeout = '0';", False),
        ("SET lock_timeout = '0ms';", False),
        ("SET lock_timeout = '5s'; RESET lock_timeout;", False),
        ("SET lock_timeout = '5s'; RESET ALL;", False),
        ("SET lock_timeout = '5s'; SET lock_timeout TO DEFAULT;", False),
        ("SET statement_timeout = '5s';", False),
        ("SET LOCAL lock_timeout = '5s';", False),  # No transaction: has no effect.
        ("BEGIN; SET LOCAL lock_timeout = '5s';", True),
        ("BEGIN; SET LOCAL lock_timeout = '5s'; COMMIT;", False),
        ("BEGIN; SET lock_timeout = '5s'; COMMIT;", True),
        ("BEGIN; SET lock_timeout = '5s'; ROLLBACK;", False),
        ("SET lock_timeout = '5s'; BEGIN; ROLLBACK;", True),
    ],
)
def test_lock_timeout_tracking(sql: str, expected: bool) -> None:
    assert _walk(sql).lock_timeout_set is expected


def test_set_local_counts_inside_a_transactional_unit() -> None:
    assert _walk("SET LOCAL lock_timeout = '5s';", transactional=True).lock_timeout_set


def test_locks_accumulate_until_commit() -> None:
    sql = (
        "BEGIN; CREATE INDEX i ON prices (a); ALTER TABLE prices ADD COLUMN c text;"
        " UPDATE stores SET x = 1;"
    )

    ctx = _walk(sql)

    assert ctx.locks_held == {
        "prices": LockLevel.ACCESS_EXCLUSIVE,
        "stores": LockLevel.ROW_EXCLUSIVE,
    }
    assert _walk(sql + " COMMIT;").locks_held == {}


def test_locks_are_not_tracked_outside_a_transaction() -> None:
    assert _walk("ALTER TABLE prices ADD COLUMN c text;").locks_held == {}


def test_validated_not_null_check_proves_the_column() -> None:
    ctx = _walk(
        "ALTER TABLE prices ADD CONSTRAINT nn CHECK (currency IS NOT NULL) NOT VALID;"
        "ALTER TABLE prices VALIDATE CONSTRAINT nn;"
    )

    assert ctx.not_null_columns == {("prices", "currency")}


def test_not_valid_check_alone_proves_nothing() -> None:
    ctx = _walk("ALTER TABLE prices ADD CONSTRAINT nn CHECK (currency IS NOT NULL) NOT VALID;")

    assert ctx.not_null_columns == set()


def test_check_validated_immediately_proves_the_column() -> None:
    ctx = _walk("ALTER TABLE prices ADD CONSTRAINT nn CHECK (currency IS NOT NULL);")

    assert ctx.not_null_columns == {("prices", "currency")}
