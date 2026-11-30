"""Column rules: MG003, MG004, MG005, MG011, MG013, MG016."""

from __future__ import annotations

from collections.abc import Iterable

from pglast import ast
from pglast.enums import AlterTableType, ConstrType, ObjectType

from migrationguard.analysis.alter_table import added_columns, commands, not_null_constraints
from migrationguard.analysis.context import AnalysisContext
from migrationguard.analysis.locks import LockLevel
from migrationguard.analysis.names import qualified_names, table_name
from migrationguard.analysis.pg_versions import (
    NOT_NULL_NOT_VALID,
    VIRTUAL_GENERATED_COLUMNS,
    supports,
)
from migrationguard.analysis.volatility import SERIAL_TYPES, volatile_calls
from migrationguard.catalog.models import Catalog
from migrationguard.i18n import Text
from migrationguard.parsing.statement import Statement
from migrationguard.risk.models import Operation
from migrationguard.rules.base import Finding, Rule, altered_existing_table
from migrationguard.rules.registry import register
from migrationguard.rules.severity import Severity


def _type_name(column: ast.ColumnDef) -> str:
    names = qualified_names(column.typeName.names if column.typeName else None)
    return names[-1].lower() if names else "?"


def _column_constraints(column: ast.ColumnDef, kind: ConstrType) -> list[ast.Constraint]:
    return [
        c for c in column.constraints or () if isinstance(c, ast.Constraint) and c.contype == kind
    ]


def _rewrite_reason(column: ast.ColumnDef, catalog: Catalog | None) -> Text | None:
    """Explain why adding ``column`` rewrites the table, or None when it does not."""
    type_name = _type_name(column)
    if type_name in SERIAL_TYPES:
        return Text(
            en=f"type {type_name} adds DEFAULT nextval(), which is volatile",
            es=f"el tipo {type_name} agrega DEFAULT nextval(), que es volátil",
        )
    if _column_constraints(column, ConstrType.CONSTR_IDENTITY):
        return Text(
            en="an IDENTITY column takes a new sequence value for every existing row",
            es="una columna IDENTITY toma un valor nuevo de la secuencia para cada fila existente",
        )
    defaults = [
        c.raw_expr
        for c in column.constraints or ()
        if isinstance(c, ast.Constraint) and c.contype == ConstrType.CONSTR_DEFAULT
    ]
    if column.raw_default is not None:
        defaults.append(column.raw_default)
    for expression in defaults:
        if expression is None:
            continue
        calls = volatile_calls(expression, catalog)
        if calls:
            return Text(
                en=f"DEFAULT calls volatile function {calls[0]}()",
                es=f"DEFAULT llama a la función volátil {calls[0]}()",
            )
    return None


def _stored_generated(column: ast.ColumnDef) -> bool:
    # generated_kind is 's' for STORED and 'v' for VIRTUAL (the default on PostgreSQL 18).
    return any(
        c.generated_kind == "s" for c in _column_constraints(column, ConstrType.CONSTR_GENERATED)
    )


@register
class AddColumnVolatileDefault(Rule):
    id = "MG003"
    name = "add-column-volatile-default"
    default_severity = Severity.ERROR
    summary = "ADD COLUMN with a volatile default rewrites the whole table"
    operation = Operation.REWRITE

    def check(self, stmt: Statement, ctx: AnalysisContext) -> Iterable[Finding]:
        target = altered_existing_table(stmt, ctx)
        if target is None:
            return
        node, table = target
        for column in added_columns(node):
            reason = _rewrite_reason(column, ctx.catalog)
            if reason is None:
                continue
            yield self.finding(
                stmt,
                ctx,
                message=Text(
                    en=(
                        f"Adding column '{column.colname}' to '{table}' rewrites every row under "
                        f"an ACCESS EXCLUSIVE lock: {reason.en}."
                    ),
                    es=(
                        f"Agregar la columna '{column.colname}' a '{table}' reescribe cada fila "
                        f"bajo un lock ACCESS EXCLUSIVE: {reason.es}."
                    ),
                ),
                suggestion=Text(
                    en=(
                        "Add the column without a default, backfill it in batches, "
                        "then SET DEFAULT in a separate migration."
                    ),
                    es=(
                        "Agrega la columna sin default, llénala por lotes y después haz "
                        "SET DEFAULT en otra migración."
                    ),
                ),
                lock=LockLevel.ACCESS_EXCLUSIVE,
                tables=(table,),
            )


@register
class AddColumnStoredGenerated(Rule):
    id = "MG016"
    name = "add-column-stored-generated"
    default_severity = Severity.ERROR
    summary = "ADD COLUMN ... GENERATED ALWAYS AS (...) STORED rewrites the whole table"
    operation = Operation.REWRITE

    def check(self, stmt: Statement, ctx: AnalysisContext) -> Iterable[Finding]:
        target = altered_existing_table(stmt, ctx)
        if target is None:
            return
        node, table = target
        for column in added_columns(node):
            if not _stored_generated(column):
                continue
            if supports(ctx.pg_version, VIRTUAL_GENERATED_COLUMNS):
                suggestion = Text(
                    en=(
                        "Make it VIRTUAL (PostgreSQL 18+): it is computed on read and adding it "
                        "does not touch the rows. Keep STORED only if it must be indexed."
                    ),
                    es=(
                        "Hazla VIRTUAL (PostgreSQL 18+): se calcula al leer y agregarla no toca "
                        "las filas. Deja STORED solo si necesita un índice."
                    ),
                )
            else:
                suggestion = Text(
                    en=(
                        "Add a plain column, fill new rows with a trigger and old ones with a "
                        "batched backfill; on PostgreSQL 18 a VIRTUAL generated column needs no "
                        "rewrite."
                    ),
                    es=(
                        "Agrega una columna normal, llena las filas nuevas con un trigger y las "
                        "existentes por lotes; en PostgreSQL 18 una columna generada VIRTUAL no "
                        "necesita reescritura."
                    ),
                )
            yield self.finding(
                stmt,
                ctx,
                message=Text(
                    en=(
                        f"Adding stored generated column '{column.colname}' to '{table}' "
                        "computes and writes it for every row, rewriting the table under "
                        "ACCESS EXCLUSIVE."
                    ),
                    es=(
                        f"Agregar la columna generada STORED '{column.colname}' a '{table}' la "
                        "calcula y la escribe en cada fila, reescribiendo la tabla bajo "
                        "ACCESS EXCLUSIVE."
                    ),
                ),
                suggestion=suggestion,
                lock=LockLevel.ACCESS_EXCLUSIVE,
                tables=(table,),
            )


# Target types where some changes are binary compatible and skip the rewrite:
# varchar(n) -> larger n or text, and raising numeric precision.
_MAYBE_BINARY_COMPATIBLE = frozenset({"text", "varchar", "numeric", "varbit"})


@register
class AlterColumnType(Rule):
    id = "MG004"
    name = "alter-column-type"
    default_severity = Severity.ERROR
    summary = "ALTER COLUMN ... TYPE rewrites the table under ACCESS EXCLUSIVE"
    operation = Operation.REWRITE

    def check(self, stmt: Statement, ctx: AnalysisContext) -> Iterable[Finding]:
        target = altered_existing_table(stmt, ctx)
        if target is None:
            return
        node, table = target
        for cmd in commands(node, AlterTableType.AT_AlterColumnType):
            if not isinstance(cmd.def_, ast.ColumnDef):
                continue
            new_type = _type_name(cmd.def_)
            has_using = cmd.def_.raw_default is not None  # pglast stores USING here.
            maybe_safe = new_type in _MAYBE_BINARY_COMPATIBLE and not has_using
            message = Text(
                en=(
                    f"Changing the type of '{table}.{cmd.name}' to {new_type} rewrites the "
                    "table and its indexes under an ACCESS EXCLUSIVE lock"
                ),
                es=(
                    f"Cambiar el tipo de '{table}.{cmd.name}' a {new_type} reescribe la tabla y "
                    "sus índices bajo un lock ACCESS EXCLUSIVE"
                ),
            )
            if maybe_safe:
                message += Text(
                    en=(
                        ", unless it only widens a compatible type "
                        "(varchar(n) to a larger n or to text, more numeric precision)"
                    ),
                    es=(
                        ", salvo que solo amplíe un tipo compatible "
                        "(varchar(n) a una n mayor o a text, más precisión en numeric)"
                    ),
                )
            yield self.finding(
                stmt,
                ctx,
                message=message + Text(en=".", es="."),
                suggestion=Text(
                    en=(
                        "Add a new column, write to both, backfill in batches, switch reads, "
                        "then drop the old column."
                    ),
                    es=(
                        "Agrega una columna nueva, escribe en ambas, llénala por lotes, cambia "
                        "las lecturas y después borra la columna vieja."
                    ),
                ),
                lock=LockLevel.ACCESS_EXCLUSIVE,
                tables=(table,),
                severity=Severity.WARNING if maybe_safe else None,
            )


@register
class SetNotNull(Rule):
    id = "MG005"
    name = "set-not-null"
    default_severity = Severity.WARNING
    summary = "SET NOT NULL scans the whole table under ACCESS EXCLUSIVE"
    operation = Operation.SCAN

    def check(self, stmt: Statement, ctx: AnalysisContext) -> Iterable[Finding]:
        target = altered_existing_table(stmt, ctx)
        if target is None:
            return
        node, table = target
        columns = [
            (cmd.name or "?", "SET NOT NULL")
            for cmd in commands(node, AlterTableType.AT_SetNotNull)
        ]
        if supports(ctx.pg_version, NOT_NULL_NOT_VALID):
            # PostgreSQL 18: a NOT NULL table constraint validated in the same statement.
            columns += [
                (column, "ADD CONSTRAINT ... NOT NULL")
                for column, constraint in not_null_constraints(node)
                if not constraint.skip_validation
            ]
        for column, what in columns:
            if (table, column) in ctx.not_null_columns:
                continue  # Already proven NOT NULL by a validated constraint: no scan.
            yield self.finding(
                stmt,
                ctx,
                message=Text(
                    en=(
                        f"{what} on '{table}.{column}' scans every row while holding "
                        "ACCESS EXCLUSIVE."
                    ),
                    es=(
                        f"{what} sobre '{table}.{column}' recorre cada fila mientras mantiene "
                        "ACCESS EXCLUSIVE."
                    ),
                ),
                suggestion=self._suggestion(table, column, ctx.pg_version),
                lock=LockLevel.ACCESS_EXCLUSIVE,
                tables=(table,),
            )

    @staticmethod
    def _suggestion(table: str, column: str, pg_version: int) -> Text:
        if supports(pg_version, NOT_NULL_NOT_VALID):
            name = f"{table.rsplit('.', 1)[-1]}_{column}_not_null"
            return Text(
                en=(
                    f"Add CONSTRAINT {name} NOT NULL {column} NOT VALID, then VALIDATE "
                    f"CONSTRAINT {name} in another migration (PostgreSQL 18+; validation does "
                    "not block reads or writes)."
                ),
                es=(
                    f"Agrega CONSTRAINT {name} NOT NULL {column} NOT VALID y después VALIDATE "
                    f"CONSTRAINT {name} en otra migración (PostgreSQL 18+; la validación no "
                    "bloquea lecturas ni escrituras)."
                ),
            )
        return Text(
            en=(
                f"Add CHECK ({column} IS NOT NULL) NOT VALID, VALIDATE it in another migration, "
                "then SET NOT NULL (no scan on PostgreSQL 12+) and drop the check."
            ),
            es=(
                f"Agrega CHECK ({column} IS NOT NULL) NOT VALID, valídalo con VALIDATE en otra "
                "migración, después haz SET NOT NULL (sin recorrido en PostgreSQL 12+) y borra "
                "el CHECK."
            ),
        )


@register
class DropColumn(Rule):
    id = "MG011"
    name = "drop-column"
    default_severity = Severity.WARNING
    summary = "DROP COLUMN breaks the application version that still reads it"

    def check(self, stmt: Statement, ctx: AnalysisContext) -> Iterable[Finding]:
        target = altered_existing_table(stmt, ctx)
        if target is None:
            return
        node, table = target
        for cmd in commands(node, AlterTableType.AT_DropColumn):
            yield self.finding(
                stmt,
                ctx,
                message=Text(
                    en=(
                        f"Dropping '{table}.{cmd.name}' breaks the running version of the "
                        "application if it still selects or writes that column."
                    ),
                    es=(
                        f"Borrar '{table}.{cmd.name}' rompe la versión de la aplicación que está "
                        "corriendo si todavía lee o escribe esa columna."
                    ),
                ),
                suggestion=Text(
                    en=(
                        "Expand/contract: stop using the column in the code and deploy that "
                        "first, then drop it in a later release."
                    ),
                    es=(
                        "Expandir/contraer: primero deja de usar la columna en el código y "
                        "despliega eso, después bórrala en una versión posterior."
                    ),
                ),
                lock=LockLevel.ACCESS_EXCLUSIVE,
                tables=(table,),
            )


@register
class RenameColumnOrTable(Rule):
    id = "MG013"
    name = "rename-column-or-table"
    default_severity = Severity.WARNING
    summary = "RENAME breaks the running application instantly"

    def check(self, stmt: Statement, ctx: AnalysisContext) -> Iterable[Finding]:
        node = stmt.node
        if not isinstance(node, ast.RenameStmt) or node.relation is None:
            return
        is_column = (
            node.renameType == ObjectType.OBJECT_COLUMN
            and node.relationType == ObjectType.OBJECT_TABLE
        )
        if not is_column and node.renameType != ObjectType.OBJECT_TABLE:
            return
        if ctx.is_new_table(node.relation):
            return
        table = table_name(node.relation)
        old = f"{table}.{node.subname}" if is_column else table
        yield self.finding(
            stmt,
            ctx,
            message=Text(
                en=(
                    f"Renaming '{old}' to '{node.newname}' makes every query of the running "
                    "version that uses the old name fail immediately."
                ),
                es=(
                    f"Renombrar '{old}' a '{node.newname}' hace que falle de inmediato cada "
                    "consulta de la versión que está corriendo y usa el nombre viejo."
                ),
            ),
            suggestion=Text(
                en=(
                    "Add the new column and write to both (or expose a compatibility view), "
                    "move the code over, then remove the old name in a later release."
                ),
                es=(
                    "Agrega la columna nueva y escribe en ambas (o expón una vista de "
                    "compatibilidad), cambia el código y quita el nombre viejo en una versión "
                    "posterior."
                ),
            ),
            lock=LockLevel.ACCESS_EXCLUSIVE,
            tables=(table,),
        )
