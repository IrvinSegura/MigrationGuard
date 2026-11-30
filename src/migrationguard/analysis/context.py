"""Mutable state carried while walking the statements of one migration unit."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from pglast import ast
from pglast.enums import AlterTableType, ConstrType, NullTestType, TransactionStmtKind
from pglast.enums import VariableSetKind as SetKind

from migrationguard.analysis.alter_table import added_constraints, commands, not_null_constraints
from migrationguard.analysis.locks import LockLevel, locks_for
from migrationguard.analysis.names import table_name
from migrationguard.catalog.models import Catalog
from migrationguard.parsing.statement import Statement
from migrationguard.sources.base import MigrationUnit

_BEGIN_KINDS = {TransactionStmtKind.TRANS_STMT_BEGIN, TransactionStmtKind.TRANS_STMT_START}
_COMMIT_KINDS = {TransactionStmtKind.TRANS_STMT_COMMIT, TransactionStmtKind.TRANS_STMT_PREPARE}
_ROLLBACK_KINDS = {TransactionStmtKind.TRANS_STMT_ROLLBACK}

# '0', '0ms', ' 0 s '... all disable the timeout.
_ZERO_DURATION = re.compile(r"^\s*0+\s*(us|ms|s|min|h|d)?\s*$", re.IGNORECASE)


def _is_zero(value: ast.Node | None) -> bool:
    if not isinstance(value, ast.A_Const) or value.isnull:
        return True
    match value.val:
        case ast.Integer(ival=number):
            return number == 0
        case ast.String(sval=text):
            return bool(_ZERO_DURATION.match(text or ""))
        case _:
            return False


def _not_null_column(constraint: ast.Constraint) -> str | None:
    """Column ``c`` when the constraint is exactly ``CHECK (c IS NOT NULL)``."""
    expression = constraint.raw_expr
    if (
        isinstance(expression, ast.NullTest)
        and expression.nulltesttype == NullTestType.IS_NOT_NULL
        and isinstance(expression.arg, ast.ColumnRef)
    ):
        fields = expression.arg.fields or ()
        if len(fields) == 1 and isinstance(fields[0], ast.String):
            return str(fields[0].sval)
    return None


@dataclass
class AnalysisContext:
    pg_version: int
    unit: MigrationUnit
    in_transaction: bool = False
    lock_timeout_set: bool = False
    created_tables: set[str] = field(default_factory=set)
    # Strongest lock per relation held by the open transaction (released at COMMIT/ROLLBACK).
    locks_held: dict[str, LockLevel] = field(default_factory=dict)
    # (table, column) pairs proven NOT NULL by a validated CHECK (column IS NOT NULL).
    not_null_columns: set[tuple[str, str]] = field(default_factory=set)
    # Online mode: sizes and function volatility of the target database.
    catalog: Catalog | None = None
    _lock_timeout_is_local: bool = False
    _lock_timeout_set_in_transaction: bool = False
    _pending_not_null_checks: dict[tuple[str, str], str] = field(default_factory=dict)

    def is_new(self, name: str) -> bool:
        """True when ``name`` was created earlier in this unit, so the table is still empty."""
        return name in self.created_tables or name.rsplit(".", 1)[-1] in self.created_tables

    def is_new_table(self, relation: ast.RangeVar) -> bool:
        return self.is_new(table_name(relation))

    def apply(self, stmt: Statement) -> None:
        """Update the state after the rules have seen ``stmt``."""
        node = stmt.node
        if isinstance(node, ast.TransactionStmt):
            self._apply_transaction(node)
            return
        if self.in_transaction:
            for lock in locks_for(node):
                self.locks_held[lock.relation] = max(
                    lock.level, self.locks_held.get(lock.relation, lock.level)
                )
        match node:
            case ast.VariableSetStmt():
                self._apply_set(node)
            case ast.CreateStmt(relation=ast.RangeVar() as relation):
                self.created_tables.add(table_name(relation))
            case ast.CreateTableAsStmt(into=ast.IntoClause(rel=ast.RangeVar() as relation)):
                self.created_tables.add(table_name(relation))
            case ast.AlterTableStmt(relation=ast.RangeVar() as relation):
                self._track_not_null_checks(table_name(relation), node)
            case _:
                pass

    def _apply_transaction(self, node: ast.TransactionStmt) -> None:
        if node.kind in _BEGIN_KINDS:
            self.in_transaction = True
            self._lock_timeout_set_in_transaction = False
            return
        if node.kind not in _COMMIT_KINDS | _ROLLBACK_KINDS:
            return
        # SET LOCAL ends with the transaction; a plain SET is undone only by ROLLBACK.
        if self._lock_timeout_set_in_transaction and (
            self._lock_timeout_is_local or node.kind in _ROLLBACK_KINDS
        ):
            self.lock_timeout_set = False
        self.in_transaction = False
        self._lock_timeout_set_in_transaction = False
        self.locks_held.clear()

    def _apply_set(self, node: ast.VariableSetStmt) -> None:
        if node.kind == SetKind.VAR_RESET_ALL:
            self.lock_timeout_set = False
            return
        if (node.name or "").lower() != "lock_timeout":
            return
        if node.kind in (SetKind.VAR_RESET, SetKind.VAR_SET_DEFAULT):
            self.lock_timeout_set = False
            return
        if node.kind != SetKind.VAR_SET_VALUE:
            return
        if node.is_local and not self.in_transaction:
            return  # SET LOCAL outside a transaction has no effect (PostgreSQL only warns).
        value = node.args[0] if node.args else None
        self.lock_timeout_set = not _is_zero(value)
        self._lock_timeout_is_local = bool(node.is_local)
        self._lock_timeout_set_in_transaction = self.in_transaction

    def _track_not_null_checks(self, table: str, node: ast.AlterTableStmt) -> None:
        for constraint in added_constraints(node, ConstrType.CONSTR_CHECK):
            column = _not_null_column(constraint)
            if column is None:
                continue
            if constraint.skip_validation:  # NOT VALID: proven only after VALIDATE CONSTRAINT.
                if constraint.conname:
                    self._pending_not_null_checks[(table, constraint.conname)] = column
            else:
                self.not_null_columns.add((table, column))
        # PostgreSQL 18: ADD CONSTRAINT name NOT NULL column [NOT VALID].
        for column, constraint in not_null_constraints(node):
            if constraint.skip_validation:
                if constraint.conname:
                    self._pending_not_null_checks[(table, constraint.conname)] = column
            else:
                self.not_null_columns.add((table, column))
        for cmd in commands(node, AlterTableType.AT_ValidateConstraint):
            column = self._pending_not_null_checks.pop((table, cmd.name or ""), None)
            if column is not None:
                self.not_null_columns.add((table, column))
