from __future__ import annotations

from pathlib import Path

import pytest

from conftest import FIXTURES
from migrationguard.config.models import FlywaySettings
from migrationguard.sources.base import SourceError
from migrationguard.sources.flyway import (
    TRANSACTIONAL_LOCK_HOLDER,
    find_locations,
    load_flyway,
    transactional_lock_enabled,
)

PROJECT = FIXTURES / "flyway_project"


def test_versioned_in_numeric_order_then_repeatable_and_no_undo() -> None:
    units = load_flyway(PROJECT, FlywaySettings())

    assert [u.id for u in units] == [
        "V1__create_prices",
        "V1.1__index_prices",
        "V2__concurrent_index",
        "V3__in_transaction",
        "V10__drop_legacy",
        "R__price_view",
    ]


def test_execute_in_transaction_false_is_read_from_conf_file() -> None:
    units = {u.id: u for u in load_flyway(PROJECT, FlywaySettings())}

    assert units["V2__concurrent_index"].transactional is False
    assert units["V3__in_transaction"].transactional is True


def test_locations_come_from_flyway_conf() -> None:
    assert find_locations(PROJECT, FlywaySettings()) == [PROJECT / "sql"]


def test_configured_locations_win(tmp_path: Path) -> None:
    (tmp_path / "migrations").mkdir()
    (tmp_path / "migrations" / "V1__init.sql").write_text("SELECT 1;", encoding="utf-8")

    units = load_flyway(tmp_path, FlywaySettings(locations=["migrations"]))

    assert [u.id for u in units] == ["V1__init"]


def test_spring_boot_default_location(tmp_path: Path) -> None:
    location = tmp_path / "src" / "main" / "resources" / "db" / "migration"
    location.mkdir(parents=True)
    (location / "V1__init.sql").write_text("SELECT 1;", encoding="utf-8")

    assert find_locations(tmp_path, FlywaySettings()) == [location]


def test_no_migrations_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(SourceError, match="No Flyway migrations"):
        load_flyway(tmp_path, FlywaySettings())


def _transactional(
    tmp_path: Path, sql: str, conf: str | None = None, settings: FlywaySettings | None = None
) -> bool:
    (tmp_path / "V1__script.sql").write_text(sql, encoding="utf-8")
    if conf is not None:
        (tmp_path / "V1__script.sql.conf").write_text(conf, encoding="utf-8")
    [unit] = load_flyway(tmp_path, settings or FlywaySettings())
    return unit.transactional


@pytest.mark.parametrize(
    "sql",
    [
        "-- Flyway runs this script without a transaction\nCREATE INDEX CONCURRENTLY i ON t (a);",
        "CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS i ON t (a);",
        "DROP INDEX CONCURRENTLY IF EXISTS i;",
        "CREATE INDEX CONCURRENTLY i ON t (a); CREATE INDEX CONCURRENTLY j ON t (b);",
        "VACUUM ANALYZE t;",
        "REINDEX SCHEMA public;",
        "ALTER SYSTEM SET work_mem = '64MB';",
        "DISCARD ALL;",
        "CREATE DATABASE reports;",
        "DROP TABLESPACE fast;",
    ],
)
def test_flyway_detects_statements_that_cannot_run_in_a_transaction(
    tmp_path: Path, sql: str
) -> None:
    assert _transactional(tmp_path, sql) is False


@pytest.mark.parametrize(
    "sql",
    [
        "CREATE INDEX i ON t (a);",
        "ANALYZE t;",
        "REINDEX TABLE CONCURRENTLY t;",  # Not in Flyway's list: it stays in the transaction.
        "DISCARD PLANS;",
        "ALTER TYPE mood ADD VALUE 'meh';",  # Outside a transaction only before PostgreSQL 12.
        "this is not sql",
    ],
)
def test_other_statements_run_in_a_transaction(tmp_path: Path, sql: str) -> None:
    assert _transactional(tmp_path, sql) is True


def test_mixed_script_keeps_the_transaction_unless_mixed(tmp_path: Path) -> None:
    sql = "SET lock_timeout = '5s';\nCREATE INDEX CONCURRENTLY i ON t (a);"

    assert _transactional(tmp_path, sql) is True
    assert _transactional(tmp_path, sql, settings=FlywaySettings(mixed=True)) is False


def test_mixed_is_read_from_flyway_conf(tmp_path: Path) -> None:
    (tmp_path / "flyway.conf").write_text("flyway.mixed=true\n", encoding="utf-8")
    sql = "SET lock_timeout = '5s';\nCREATE INDEX CONCURRENTLY i ON t (a);"

    assert _transactional(tmp_path, sql) is False
    assert _transactional(tmp_path, sql, settings=FlywaySettings(mixed=False)) is True


def test_script_config_wins_over_detection(tmp_path: Path) -> None:
    sql = "CREATE INDEX CONCURRENTLY i ON t (a);"

    assert _transactional(tmp_path, sql, conf="executeInTransaction=true\n") is True
    assert _transactional(tmp_path, "SELECT 1;", conf="executeInTransaction=false\n") is False


def test_units_record_the_transactional_lock_by_default(tmp_path: Path) -> None:
    (tmp_path / "V1__init.sql").write_text("SELECT 1;", encoding="utf-8")

    [unit] = load_flyway(tmp_path, FlywaySettings())

    assert unit.open_transaction_holder == TRANSACTIONAL_LOCK_HOLDER


@pytest.mark.parametrize(
    ("name", "text"),
    [
        (
            "application.yml",
            "spring:\n  flyway:\n    postgresql:\n      transactional-lock: false  # session\n",
        ),
        ("application.yaml", "spring.flyway.postgresql.transactionalLock: 'false'\n"),
        (
            "application.yml",
            "spring:\n  flyway:\n    postgresql:\n      transactional-lock: true\n"
            "---\nspring:\n  flyway.postgresql:\n    transactional_lock: false\n",
        ),
        ("application.properties", "# lock\nspring.flyway.postgresql.transactional-lock=false\n"),
    ],
)
def test_spring_boot_setting_turns_the_lock_off(tmp_path: Path, name: str, text: str) -> None:
    resources = tmp_path / "src" / "main" / "resources"
    resources.mkdir(parents=True)
    (resources / name).write_text(text, encoding="utf-8")

    assert transactional_lock_enabled(tmp_path, FlywaySettings()) is False


def test_other_spring_keys_leave_the_lock_on(tmp_path: Path) -> None:
    (tmp_path / "application.yml").write_text(
        "spring:\n  flyway:\n    transactional-lock: false\n"
        "other:\n  postgresql:\n    transactional-lock: false\n",
        encoding="utf-8",
    )

    assert transactional_lock_enabled(tmp_path, FlywaySettings()) is True


def test_flyway_conf_and_config_set_the_lock(tmp_path: Path) -> None:
    (tmp_path / "flyway.conf").write_text(
        "flyway.postgresql.transactional.lock=false\n", encoding="utf-8"
    )

    assert transactional_lock_enabled(tmp_path, FlywaySettings()) is False
    assert transactional_lock_enabled(tmp_path, FlywaySettings(transactional_lock=True)) is True
