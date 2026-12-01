"""Which migration to probe, what runs before it and which tables it locks."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from pglast import ast
from pglast.enums import AlterTableType, ConstrType

from migrationguard.analysis.alter_table import commands
from migrationguard.analysis.locks import LockLevel, locks_for
from migrationguard.analysis.names import qualified_names, table_name
from migrationguard.parsing.parser import parse
from migrationguard.probe.models import ProbeError
from migrationguard.sources.base import MigrationUnit, read_sql_file

# Version tables of migration tools: every migration writes to them, nobody queries them.
BOOKKEEPING_TABLES = frozenset({"alembic_version", "flyway_schema_history"})


@dataclass(frozen=True)
class ScriptStatement:
    sql: str
    # Line in the source file; None for the BEGIN/COMMIT added around a transactional unit.
    line: int | None
    locks: tuple[tuple[str, LockLevel], ...] = ()

    @property
    def lock_label(self) -> str | None:
        if not self.locks:
            return None
        relation, level = max(self.locks, key=lambda lock: lock[1])
        return f"{level.label} on {relation}"


@dataclass(frozen=True)
class ProbePlan:
    target: MigrationUnit
    # Setup files, then every migration before the target, in the order they run.
    setup: tuple[MigrationUnit, ...]


def select_target(units: Sequence[MigrationUnit], migration: str | None) -> int:
    """Index of the unit to probe: the one named ``migration``, else the last one."""
    if not units:
        raise ProbeError("no migrations found")
    if migration is None:
        return len(units) - 1
    for index, unit in enumerate(units):
        if migration in (unit.id, unit.source_file.name, unit.source_file.stem):
            return index
    known = ", ".join(unit.id for unit in units[-5:])
    raise ProbeError(f"migration {migration!r} not found (the last ones are: {known})")


def setup_unit(path: Path) -> MigrationUnit:
    """A ``--setup`` or ``--seed`` file, run like psql runs a plain file."""
    return MigrationUnit(
        id=path.stem, source_file=path, sql=read_sql_file(path), transactional=False
    )


def build_plan(
    units: Sequence[MigrationUnit], migration: str | None, setup_files: Sequence[Path] = ()
) -> ProbePlan:
    index = select_target(units, migration)
    previous = [setup_unit(path) for path in setup_files] + list(units[:index])
    for unit in [*previous, units[index]]:
        if unit.unanalyzable_reason is not None:
            raise ProbeError(
                f"migration {unit.id} cannot be generated offline ({unit.unanalyzable_reason}), "
                "so the probe cannot run it; pass the schema it creates with --setup"
            )
    return ProbePlan(target=units[index], setup=tuple(previous))


def _line(unit: MigrationUnit, offset: int, line: int) -> int:
    source = unit.source_lines(offset)
    return source[0] if source else line


def script(unit: MigrationUnit) -> list[ScriptStatement]:
    """The statements of ``unit`` in the order they run, one per round trip (like psql).

    A multi-statement query would run as one implicit transaction, where CONCURRENTLY
    operations fail. A transactional unit without its own BEGIN gets one, as Flyway does.
    Raises SqlParseError for invalid SQL.
    """
    statements = parse(unit.sql)
    steps = [
        ScriptStatement(
            sql=stmt.sql,
            line=_line(unit, stmt.offset, stmt.line),
            locks=tuple((lock.relation, lock.level) for lock in locks_for(stmt.node)),
        )
        for stmt in statements
    ]
    has_transaction_control = any(isinstance(s.node, ast.TransactionStmt) for s in statements)
    if unit.transactional and not has_transaction_control and steps:
        return [ScriptStatement("BEGIN", None), *steps, ScriptStatement("COMMIT", None)]
    return steps


@dataclass(frozen=True)
class PlannedForeignKey:
    """A foreign key the migration adds to existing columns (``ADD CONSTRAINT ... FOREIGN``)."""

    table: str
    columns: tuple[str, ...]
    parent: str
    # Empty when the migration names no columns: the parent's primary key is meant.
    parent_columns: tuple[str, ...]


def planned_foreign_keys(unit: MigrationUnit) -> list[PlannedForeignKey]:
    """Foreign keys ``unit`` adds, so the generated data (and the load) already satisfies them.

    Without this, rows written before the migration would point nowhere and the probe would
    measure a migration that fails on data no real application has.
    """
    planned: list[PlannedForeignKey] = []
    for stmt in parse(unit.sql):
        node = stmt.node
        if not isinstance(node, ast.AlterTableStmt) or node.relation is None:
            continue
        for cmd in commands(node, AlterTableType.AT_AddConstraint):
            constraint = cmd.def_
            if (
                not isinstance(constraint, ast.Constraint)
                or constraint.contype != ConstrType.CONSTR_FOREIGN
                or constraint.pktable is None
                or not constraint.fk_attrs
            ):
                continue
            planned.append(
                PlannedForeignKey(
                    table=table_name(node.relation),
                    columns=tuple(qualified_names(constraint.fk_attrs)),
                    parent=table_name(constraint.pktable),
                    parent_columns=tuple(qualified_names(constraint.pk_attrs)),
                )
            )
    return planned


def locked_tables(unit: MigrationUnit) -> list[str]:
    """Tables that ``unit`` locks and that already existed before it, in order of first use.

    Tables the migration creates itself are empty and nobody queries them yet, so there is
    nothing to fill or to measure on them.
    """
    created: set[str] = set()
    tables: list[str] = []
    for stmt in parse(unit.sql):
        node = stmt.node
        if isinstance(node, ast.CreateStmt) and node.relation is not None:
            created.add(table_name(node.relation))
            continue
        for lock in locks_for(node):
            # A DROP/REINDEX of an index names the index, not a table; the probe resolves
            # names in the database and ignores what is not a table.
            name = lock.relation.rsplit(".", 1)[-1]
            if name in BOOKKEEPING_TABLES:
                continue
            if lock.relation not in created and lock.relation not in tables:
                tables.append(lock.relation)
    return tables
