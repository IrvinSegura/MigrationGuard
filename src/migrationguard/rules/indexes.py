"""Index rules: MG001, MG002, MG015, MG017."""

from __future__ import annotations

from collections.abc import Iterable

from pglast import ast
from pglast.enums import AlterTableType, ReindexObjectType

from migrationguard.analysis.alter_table import commands
from migrationguard.analysis.context import AnalysisContext
from migrationguard.analysis.locks import LockLevel, has_option
from migrationguard.analysis.names import table_name
from migrationguard.analysis.pg_versions import REINDEX_CONCURRENTLY
from migrationguard.i18n import Text
from migrationguard.parsing.statement import Statement
from migrationguard.risk.models import Operation
from migrationguard.rules.base import Finding, Rule
from migrationguard.rules.registry import register
from migrationguard.rules.severity import Severity


@register
class CreateIndexWithoutConcurrently(Rule):
    id = "MG001"
    name = "create-index-without-concurrently"
    default_severity = Severity.ERROR
    summary = "CREATE INDEX without CONCURRENTLY on an existing table"
    operation = Operation.INDEX_BUILD

    def check(self, stmt: Statement, ctx: AnalysisContext) -> Iterable[Finding]:
        node = stmt.node
        if not isinstance(node, ast.IndexStmt) or node.concurrent or node.relation is None:
            return
        if ctx.is_new_table(node.relation):
            return  # Created earlier in this migration, so it is empty and the build is instant.
        table = table_name(node.relation)
        yield self.finding(
            stmt,
            ctx,
            message=Text(
                en=(
                    f"CREATE INDEX on '{table}' holds a SHARE lock for the whole build, "
                    "so writes wait until it finishes."
                ),
                es=(
                    f"CREATE INDEX sobre '{table}' mantiene un lock SHARE durante toda la "
                    "construcción, así que las escrituras esperan a que termine."
                ),
            ),
            suggestion=Text(
                en=(
                    "Use CREATE INDEX CONCURRENTLY and run it outside a transaction block "
                    "(autocommit_block() in Alembic; in Flyway, a migration of its own)."
                ),
                es=(
                    "Usa CREATE INDEX CONCURRENTLY y córrelo fuera de un bloque de transacción "
                    "(autocommit_block() en Alembic; en Flyway, en una migración aparte)."
                ),
            ),
            lock=LockLevel.SHARE,
            tables=(table,),
        )


def _concurrent_operation(node: ast.Node) -> str | None:
    """Name of the CONCURRENTLY operation in ``node``, if it has one."""
    match node:
        case ast.IndexStmt(concurrent=True):
            return "CREATE INDEX CONCURRENTLY"
        case ast.DropStmt(concurrent=True):
            return "DROP INDEX CONCURRENTLY"
        case ast.ReindexStmt() if has_option(node.params, "concurrently"):
            return "REINDEX CONCURRENTLY"
        case ast.AlterTableStmt():
            for cmd in commands(node, AlterTableType.AT_DetachPartition):
                if isinstance(cmd.def_, ast.PartitionCmd) and cmd.def_.concurrent:
                    return "DETACH PARTITION CONCURRENTLY"
    return None


@register
class ConcurrentlyInTransaction(Rule):
    id = "MG002"
    name = "concurrently-in-transaction"
    default_severity = Severity.ERROR
    summary = "CONCURRENTLY operation inside a transaction block"

    def check(self, stmt: Statement, ctx: AnalysisContext) -> Iterable[Finding]:
        operation = _concurrent_operation(stmt.node)
        if operation is None or not ctx.in_transaction:
            return
        yield self.finding(
            stmt,
            ctx,
            message=Text(
                en=(
                    f"{operation} cannot run inside a transaction block; "
                    "PostgreSQL rejects it and the migration fails."
                ),
                es=(
                    f"{operation} no puede correr dentro de un bloque de transacción; "
                    "PostgreSQL lo rechaza y la migración falla."
                ),
            ),
            suggestion=Text(
                en=(
                    "Run it outside the transaction: autocommit_block() in Alembic, a migration "
                    "of its own in Flyway (or mixed=true), or no BEGIN in plain SQL."
                ),
                es=(
                    "Córrelo fuera de la transacción: autocommit_block() en Alembic, una "
                    "migración aparte en Flyway (o mixed=true), o sin BEGIN en SQL plano."
                ),
            ),
        )


@register
class ConcurrentlyBehindOpenTransaction(Rule):
    id = "MG017"
    name = "concurrently-behind-open-transaction"
    default_severity = Severity.ERROR
    summary = (
        "CREATE INDEX / REINDEX CONCURRENTLY while the migration tool holds a transaction open"
    )

    def check(self, stmt: Statement, ctx: AnalysisContext) -> Iterable[Finding]:
        holder = ctx.unit.open_transaction_holder
        operation = _concurrent_operation(stmt.node)
        # DROP INDEX and DETACH PARTITION CONCURRENTLY wait for lockers of the table only.
        if holder is None or ctx.in_transaction or operation not in _WAITS_FOR_SNAPSHOTS:
            return
        yield self.finding(
            stmt,
            ctx,
            message=Text(
                en=(
                    f"{operation} waits until every transaction older than it ends, and "
                    f"{holder.en} stays open until the migration finishes: the migration "
                    "never ends."
                ),
                es=(
                    f"{operation} espera a que termine cada transacción más antigua que él, y "
                    f"{holder.es} sigue abierta hasta que acaba la migración: la migración nunca "
                    "termina."
                ),
            ),
            suggestion=Text(
                en=(
                    "Make Flyway take a session-level lock: spring.flyway.postgresql."
                    "transactional-lock=false in Spring Boot, "
                    "flyway.postgresql.transactional.lock=false in flyway.conf."
                ),
                es=(
                    "Haz que Flyway tome un lock de sesión: spring.flyway.postgresql."
                    "transactional-lock=false en Spring Boot, "
                    "flyway.postgresql.transactional.lock=false en flyway.conf."
                ),
            ),
        )


_WAITS_FOR_SNAPSHOTS = ("CREATE INDEX CONCURRENTLY", "REINDEX CONCURRENTLY")

_REINDEX_TARGETS = {
    ReindexObjectType.REINDEX_OBJECT_INDEX: "INDEX",
    ReindexObjectType.REINDEX_OBJECT_TABLE: "TABLE",
    ReindexObjectType.REINDEX_OBJECT_SCHEMA: "SCHEMA",
    ReindexObjectType.REINDEX_OBJECT_SYSTEM: "SYSTEM",
    ReindexObjectType.REINDEX_OBJECT_DATABASE: "DATABASE",
}


@register
class ReindexWithoutConcurrently(Rule):
    id = "MG015"
    name = "reindex-without-concurrently"
    default_severity = Severity.ERROR
    summary = "REINDEX without CONCURRENTLY blocks writes and, through the index, most reads"
    operation = Operation.INDEX_BUILD
    min_pg_version = REINDEX_CONCURRENTLY  # No REINDEX CONCURRENTLY before PostgreSQL 12.

    def check(self, stmt: Statement, ctx: AnalysisContext) -> Iterable[Finding]:
        node = stmt.node
        if not isinstance(node, ast.ReindexStmt) or has_option(node.params, "concurrently"):
            return
        if node.relation is not None and ctx.is_new_table(node.relation):
            return
        target = _REINDEX_TARGETS.get(node.kind, "TABLE") if node.kind is not None else "TABLE"
        name = table_name(node.relation) if node.relation is not None else str(node.name or "")
        yield self.finding(
            stmt,
            ctx,
            message=Text(
                en=(
                    f"REINDEX {target} {name} takes SHARE on the table (blocks writes) and "
                    "ACCESS EXCLUSIVE on each index; the planner needs every index, "
                    "so most queries wait too."
                ),
                es=(
                    f"REINDEX {target} {name} toma SHARE sobre la tabla (bloquea escrituras) y "
                    "ACCESS EXCLUSIVE sobre cada índice; el planificador necesita todos los "
                    "índices, así que la mayoría de las consultas también esperan."
                ),
            ),
            suggestion=Text(
                en=f"Use REINDEX {target} CONCURRENTLY {name} outside a transaction block.",
                es=f"Usa REINDEX {target} CONCURRENTLY {name} fuera de un bloque de transacción.",
            ),
            lock=LockLevel.ACCESS_EXCLUSIVE
            if node.kind == ReindexObjectType.REINDEX_OBJECT_INDEX
            else LockLevel.SHARE,
            tables=(name,) if name else (),
        )
