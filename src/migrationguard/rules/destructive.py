"""Destructive or blocking maintenance rules: MG012, MG014."""

from __future__ import annotations

from collections.abc import Iterable

from pglast import ast
from pglast.enums import ObjectType

from migrationguard.analysis.context import AnalysisContext
from migrationguard.analysis.locks import LockLevel, has_option
from migrationguard.analysis.names import qualified_names, table_name
from migrationguard.i18n import Text
from migrationguard.parsing.statement import Statement
from migrationguard.risk.models import Operation
from migrationguard.rules.base import Finding, Rule
from migrationguard.rules.registry import register
from migrationguard.rules.severity import Severity


@register
class DropTable(Rule):
    id = "MG012"
    name = "drop-table"
    default_severity = Severity.WARNING
    summary = "DROP TABLE loses data and breaks the running application"

    def check(self, stmt: Statement, ctx: AnalysisContext) -> Iterable[Finding]:
        node = stmt.node
        if not isinstance(node, ast.DropStmt) or node.removeType != ObjectType.OBJECT_TABLE:
            return
        tables = tuple(
            name
            for name in (".".join(qualified_names(names)) for names in node.objects or ())
            if name and not ctx.is_new(name)
        )
        if not tables:
            return
        listed = ", ".join(f"'{t}'" for t in tables)
        yield self.finding(
            stmt,
            ctx,
            message=Text(
                en=(
                    f"Dropping {listed} deletes the data for good and breaks the running version "
                    "of the application if it still uses the table."
                ),
                es=(
                    f"Borrar {listed} elimina los datos para siempre y rompe la versión de la "
                    "aplicación que está corriendo si todavía usa la tabla."
                ),
            ),
            suggestion=Text(
                en=(
                    "Stop using the table in the code first; rename or archive it and drop it in "
                    "a later release once nothing reads it."
                ),
                es=(
                    "Primero deja de usar la tabla en el código; renómbrala o archívala y bórrala "
                    "en una versión posterior, cuando ya nada la lea."
                ),
            ),
            lock=LockLevel.ACCESS_EXCLUSIVE,
            tables=tables,
        )


@register
class VacuumFullOrCluster(Rule):
    id = "MG014"
    name = "vacuum-full-or-cluster"
    default_severity = Severity.ERROR
    summary = "VACUUM FULL and CLUSTER rewrite the table under ACCESS EXCLUSIVE"
    operation = Operation.REWRITE

    def check(self, stmt: Statement, ctx: AnalysisContext) -> Iterable[Finding]:
        node = stmt.node
        if isinstance(node, ast.VacuumStmt) and has_option(node.options, "full"):
            command = "VACUUM FULL"
            tables = tuple(
                table_name(r.relation)
                for r in node.rels or ()
                if isinstance(r, ast.VacuumRelation) and r.relation is not None
            )
        elif isinstance(node, ast.ClusterStmt):
            command = "CLUSTER"
            tables = (table_name(node.relation),) if node.relation is not None else ()
        else:
            return
        listed = ", ".join(f"'{t}'" for t in tables)
        target = Text(
            en=listed or "every table in the database",
            es=listed or "todas las tablas de la base de datos",
        )
        yield self.finding(
            stmt,
            ctx,
            message=Text(
                en=(
                    f"{command} rewrites {target.en} while holding ACCESS EXCLUSIVE, so all reads "
                    "and writes wait until it finishes."
                ),
                es=(
                    f"{command} reescribe {target.es} mientras mantiene ACCESS EXCLUSIVE, así que "
                    "todas las lecturas y escrituras esperan a que termine."
                ),
            ),
            suggestion=Text(
                en=(
                    "Use pg_repack (or pg_squeeze) to rebuild online, or run it in a scheduled "
                    "maintenance window instead of a migration."
                ),
                es=(
                    "Usa pg_repack (o pg_squeeze) para reconstruir en línea, o córrelo en una "
                    "ventana de mantenimiento programada en lugar de una migración."
                ),
            ),
            lock=LockLevel.ACCESS_EXCLUSIVE,
            tables=tables,
        )
