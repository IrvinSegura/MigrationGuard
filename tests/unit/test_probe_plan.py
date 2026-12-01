from __future__ import annotations

from pathlib import Path

import pytest

from migrationguard.parsing.parser import SqlParseError
from migrationguard.probe.models import ProbeError
from migrationguard.probe.plan import (
    PlannedForeignKey,
    build_plan,
    locked_tables,
    planned_foreign_keys,
    script,
    select_target,
)
from migrationguard.sources.base import MigrationUnit


def _unit(name: str, sql: str = "SELECT 1;", **extra: object) -> MigrationUnit:
    return MigrationUnit(
        id=name,
        source_file=Path(f"{name}.sql"),
        sql=sql,
        transactional=bool(extra.pop("transactional", False)),
        **extra,  # type: ignore[arg-type]
    )


def test_last_migration_is_the_default_target() -> None:
    units = [_unit("0001"), _unit("0002")]

    assert select_target(units, None) == 1
    assert select_target(units, "0001.sql") == 0
    assert select_target(units, "0001") == 0


def test_unknown_migration_lists_the_last_ones() -> None:
    with pytest.raises(ProbeError, match=r"'0009' not found.*0001, 0002"):
        select_target([_unit("0001"), _unit("0002")], "0009")


def test_no_migrations_is_an_error() -> None:
    with pytest.raises(ProbeError, match="no migrations"):
        select_target([], None)


def test_setup_files_run_before_the_earlier_migrations(tmp_path: Path) -> None:
    schema = tmp_path / "schema.sql"
    schema.write_text("CREATE TABLE prices (id int);", encoding="utf-8")

    plan = build_plan([_unit("0001"), _unit("0002"), _unit("0003")], "0002", [schema])

    assert plan.target.id == "0002"
    assert [unit.id for unit in plan.setup] == ["schema", "0001"]


def test_unanalyzable_migrations_cannot_be_probed() -> None:
    units = [_unit("0001", unanalyzable_reason="reads data"), _unit("0002")]

    with pytest.raises(ProbeError, match="0001 cannot be generated offline"):
        build_plan(units, None)


def test_transactional_unit_gets_a_transaction() -> None:
    unit = _unit(
        "V2", "CREATE INDEX i ON t (a);\nALTER TABLE t ADD COLUMN b int;", transactional=True
    )

    steps = script(unit)

    assert [s.sql for s in steps] == [
        "BEGIN",
        "CREATE INDEX i ON t (a)",
        "ALTER TABLE t ADD COLUMN b int",
        "COMMIT",
    ]
    assert [s.line for s in steps] == [None, 1, 2, None]
    assert steps[1].lock_label == "SHARE on t"
    assert steps[2].lock_label == "ACCESS EXCLUSIVE on t"


def test_unit_with_its_own_transaction_runs_as_written() -> None:
    unit = _unit("rev", "BEGIN;\nCREATE INDEX i ON t (a);\nCOMMIT;", transactional=True)

    assert [s.sql for s in script(unit)] == ["BEGIN", "CREATE INDEX i ON t (a)", "COMMIT"]


def test_plain_files_are_not_wrapped() -> None:
    unit = _unit("0001", "CREATE INDEX CONCURRENTLY i ON t (a);")

    assert [s.sql for s in script(unit)] == ["CREATE INDEX CONCURRENTLY i ON t (a)"]


def test_generated_sql_points_at_the_revision_line() -> None:
    unit = _unit("rev", "CREATE INDEX i ON t (a);", generated=True, chunks=((0, (14, 30)),))

    assert script(unit)[0].line == 14


def test_invalid_sql_raises_a_parse_error() -> None:
    with pytest.raises(SqlParseError):
        script(_unit("bad", "CREATE TABLE ("))


def test_locked_tables_skip_tables_created_by_the_migration() -> None:
    unit = _unit(
        "0001",
        """
        CREATE TABLE alerts (id int, price_id int);
        CREATE INDEX ON alerts (price_id);
        ALTER TABLE prices ADD CONSTRAINT fk FOREIGN KEY (product_id) REFERENCES products (id);
        CREATE INDEX ON prices (product_id);
        """,
    )

    assert locked_tables(unit) == ["prices", "products"]


def test_foreign_keys_the_migration_adds_are_planned() -> None:
    unit = _unit(
        "0003",
        """
        ALTER TABLE alerts ADD CONSTRAINT fk FOREIGN KEY (price_id) REFERENCES prices NOT VALID;
        ALTER TABLE s.lines ADD FOREIGN KEY (order_id, region) REFERENCES s.orders (id, region);
        ALTER TABLE alerts ADD COLUMN product_id bigint REFERENCES products (id);
        """,
    )

    assert planned_foreign_keys(unit) == [
        PlannedForeignKey("alerts", ("price_id",), "prices", ()),
        PlannedForeignKey("s.lines", ("order_id", "region"), "s.orders", ("id", "region")),
    ]


def test_migration_tool_version_tables_are_not_measured() -> None:
    unit = _unit(
        "rev",
        "CREATE INDEX i ON prices (a);\n"
        "UPDATE alembic_version SET version_num='b' WHERE alembic_version.version_num = 'a';",
    )

    assert locked_tables(unit) == ["prices"]
