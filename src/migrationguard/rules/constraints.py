"""Constraint rules: MG006, MG007, MG008, MG009."""

from __future__ import annotations

from collections.abc import Iterable

from pglast.enums import ConstrType

from migrationguard.analysis.alter_table import added_constraints
from migrationguard.analysis.context import AnalysisContext
from migrationguard.analysis.locks import LockLevel
from migrationguard.analysis.names import table_name
from migrationguard.i18n import Text
from migrationguard.parsing.statement import Statement
from migrationguard.risk.models import Operation
from migrationguard.rules.base import Finding, Rule, altered_existing_table
from migrationguard.rules.registry import register
from migrationguard.rules.severity import Severity


@register
class AddForeignKeyWithoutNotValid(Rule):
    id = "MG006"
    name = "add-foreign-key-without-not-valid"
    default_severity = Severity.ERROR
    summary = "ADD FOREIGN KEY without NOT VALID scans the table while locking both sides"
    operation = Operation.SCAN

    def check(self, stmt: Statement, ctx: AnalysisContext) -> Iterable[Finding]:
        target = altered_existing_table(stmt, ctx)
        if target is None:
            return
        node, table = target
        for constraint in added_constraints(node, ConstrType.CONSTR_FOREIGN):
            if constraint.skip_validation:
                continue
            referenced = table_name(constraint.pktable) if constraint.pktable else "?"
            yield self.finding(
                stmt,
                ctx,
                message=Text(
                    en=(
                        f"Adding a foreign key from '{table}' to '{referenced}' takes SHARE ROW "
                        "EXCLUSIVE on both tables and keeps it while every row is validated."
                    ),
                    es=(
                        f"Agregar una llave foránea de '{table}' a '{referenced}' toma SHARE ROW "
                        "EXCLUSIVE sobre ambas tablas y lo mantiene mientras se valida cada fila."
                    ),
                ),
                suggestion=Text(
                    en=(
                        "Add the constraint with NOT VALID, then run "
                        "ALTER TABLE ... VALIDATE CONSTRAINT in a separate migration."
                    ),
                    es=(
                        "Agrega la restricción con NOT VALID y después ejecuta "
                        "ALTER TABLE ... VALIDATE CONSTRAINT en otra migración."
                    ),
                ),
                lock=LockLevel.SHARE_ROW_EXCLUSIVE,
                tables=(table, referenced),
            )


@register
class AddCheckWithoutNotValid(Rule):
    id = "MG007"
    name = "add-check-without-not-valid"
    default_severity = Severity.WARNING
    summary = "ADD CHECK without NOT VALID scans the table under ACCESS EXCLUSIVE"
    operation = Operation.SCAN

    def check(self, stmt: Statement, ctx: AnalysisContext) -> Iterable[Finding]:
        target = altered_existing_table(stmt, ctx)
        if target is None:
            return
        node, table = target
        for constraint in added_constraints(node, ConstrType.CONSTR_CHECK):
            if constraint.skip_validation:
                continue
            name = f" '{constraint.conname}'" if constraint.conname else ""
            yield self.finding(
                stmt,
                ctx,
                message=Text(
                    en=(
                        f"Adding CHECK constraint{name} on '{table}' checks every row while "
                        "holding ACCESS EXCLUSIVE."
                    ),
                    es=(
                        f"Agregar la restricción CHECK{name} sobre '{table}' revisa cada fila "
                        "mientras mantiene ACCESS EXCLUSIVE."
                    ),
                ),
                suggestion=Text(
                    en=(
                        "Add it with NOT VALID (only new rows are checked), then run "
                        "VALIDATE CONSTRAINT in a separate migration; it takes a weaker lock."
                    ),
                    es=(
                        "Agrégala con NOT VALID (solo se revisan las filas nuevas) y después "
                        "ejecuta VALIDATE CONSTRAINT en otra migración; toma un lock más débil."
                    ),
                ),
                lock=LockLevel.ACCESS_EXCLUSIVE,
                tables=(table,),
            )


@register
class AddUniqueConstraint(Rule):
    id = "MG008"
    name = "add-unique-constraint"
    default_severity = Severity.ERROR
    summary = "ADD UNIQUE builds its index under ACCESS EXCLUSIVE"
    operation = Operation.INDEX_BUILD

    def check(self, stmt: Statement, ctx: AnalysisContext) -> Iterable[Finding]:
        target = altered_existing_table(stmt, ctx)
        if target is None:
            return
        node, table = target
        for constraint in added_constraints(node, ConstrType.CONSTR_UNIQUE):
            if constraint.indexname:
                continue  # UNIQUE USING INDEX reuses an index built concurrently.
            yield self.finding(
                stmt,
                ctx,
                message=Text(
                    en=(
                        f"Adding a UNIQUE constraint on '{table}' builds its index while holding "
                        "ACCESS EXCLUSIVE, so reads and writes wait for the whole build."
                    ),
                    es=(
                        f"Agregar una restricción UNIQUE sobre '{table}' construye su índice "
                        "mientras mantiene ACCESS EXCLUSIVE, así que lecturas y escrituras "
                        "esperan toda la construcción."
                    ),
                ),
                suggestion=Text(
                    en=(
                        "CREATE UNIQUE INDEX CONCURRENTLY first, then "
                        "ALTER TABLE ... ADD CONSTRAINT name UNIQUE USING INDEX index_name."
                    ),
                    es=(
                        "Primero CREATE UNIQUE INDEX CONCURRENTLY y después "
                        "ALTER TABLE ... ADD CONSTRAINT nombre UNIQUE USING INDEX nombre_indice."
                    ),
                ),
                lock=LockLevel.ACCESS_EXCLUSIVE,
                tables=(table,),
            )


@register
class AddPrimaryKey(Rule):
    id = "MG009"
    name = "add-primary-key"
    default_severity = Severity.ERROR
    summary = "ADD PRIMARY KEY on an existing table builds its index under ACCESS EXCLUSIVE"
    operation = Operation.INDEX_BUILD

    def check(self, stmt: Statement, ctx: AnalysisContext) -> Iterable[Finding]:
        target = altered_existing_table(stmt, ctx)
        if target is None:
            return
        node, table = target
        for constraint in added_constraints(node, ConstrType.CONSTR_PRIMARY):
            if constraint.indexname:
                continue  # PRIMARY KEY USING INDEX reuses an index built concurrently.
            yield self.finding(
                stmt,
                ctx,
                message=Text(
                    en=(
                        f"Adding a primary key to '{table}' builds a unique index (and checks "
                        "NOT NULL on its columns) while holding ACCESS EXCLUSIVE."
                    ),
                    es=(
                        f"Agregar una llave primaria a '{table}' construye un índice único (y "
                        "revisa NOT NULL en sus columnas) mientras mantiene ACCESS EXCLUSIVE."
                    ),
                ),
                suggestion=Text(
                    en=(
                        "CREATE UNIQUE INDEX CONCURRENTLY first, then "
                        "ALTER TABLE ... ADD CONSTRAINT name PRIMARY KEY USING INDEX index_name."
                    ),
                    es=(
                        "Primero CREATE UNIQUE INDEX CONCURRENTLY y después ALTER TABLE ... "
                        "ADD CONSTRAINT nombre PRIMARY KEY USING INDEX nombre_indice."
                    ),
                ),
                lock=LockLevel.ACCESS_EXCLUSIVE,
                tables=(table,),
            )
