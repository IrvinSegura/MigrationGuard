"""Locking rules: MG010."""

from __future__ import annotations

from collections.abc import Iterable

from migrationguard.analysis.context import AnalysisContext
from migrationguard.analysis.locks import LockLevel, locks_for
from migrationguard.i18n import Text
from migrationguard.parsing.statement import Statement
from migrationguard.rules.base import Finding, Rule
from migrationguard.rules.registry import register
from migrationguard.rules.severity import Severity


@register
class MissingLockTimeout(Rule):
    id = "MG010"
    name = "missing-lock-timeout"
    default_severity = Severity.WARNING
    summary = "ACCESS EXCLUSIVE without a lock_timeout can queue every query behind it"

    def check(self, stmt: Statement, ctx: AnalysisContext) -> Iterable[Finding]:
        if ctx.lock_timeout_set:
            return
        tables = tuple(
            dict.fromkeys(  # Keep order, drop duplicates.
                lock.relation
                for lock in locks_for(stmt.node)
                if lock.level == LockLevel.ACCESS_EXCLUSIVE and not ctx.is_new(lock.relation)
            )
        )
        if not tables:
            return
        yield self.finding(
            stmt,
            ctx,
            message=Text(
                en=(
                    "This statement needs ACCESS EXCLUSIVE. If a long query is using the table, "
                    "it waits, and every query that arrives after it, even a SELECT, waits too."
                ),
                es=(
                    "Esta sentencia necesita ACCESS EXCLUSIVE. Si una consulta larga está usando "
                    "la tabla, espera, y cada consulta que llega después, incluso un SELECT, "
                    "también espera."
                ),
            ),
            suggestion=Text(
                en=(
                    "Run SET lock_timeout = '5s'; before the statement and retry the migration "
                    "if it times out."
                ),
                es=(
                    "Ejecuta SET lock_timeout = '5s'; antes de la sentencia y reintenta la "
                    "migración si se agota el tiempo."
                ),
            ),
            lock=LockLevel.ACCESS_EXCLUSIVE,
            tables=tables,
        )
