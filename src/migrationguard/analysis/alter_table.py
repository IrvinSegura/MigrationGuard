"""Helpers to read the sub-commands of an ALTER TABLE statement."""

from __future__ import annotations

from pglast import ast
from pglast.enums import AlterTableType, ConstrType


def commands(node: ast.AlterTableStmt, *subtypes: AlterTableType) -> list[ast.AlterTableCmd]:
    """Sub-commands of ``node`` whose type is one of ``subtypes``."""
    return [
        cmd
        for cmd in node.cmds or ()
        if isinstance(cmd, ast.AlterTableCmd) and cmd.subtype in subtypes
    ]


def added_columns(node: ast.AlterTableStmt) -> list[ast.ColumnDef]:
    return [
        cmd.def_
        for cmd in commands(node, AlterTableType.AT_AddColumn)
        if isinstance(cmd.def_, ast.ColumnDef)
    ]


def added_constraints(node: ast.AlterTableStmt, *contypes: ConstrType) -> list[ast.Constraint]:
    """Constraints added by ``ADD CONSTRAINT`` or inline in ``ADD COLUMN``, filtered by type."""
    found = [
        cmd.def_
        for cmd in commands(node, AlterTableType.AT_AddConstraint)
        if isinstance(cmd.def_, ast.Constraint)
    ]
    for column in added_columns(node):
        found.extend(c for c in column.constraints or () if isinstance(c, ast.Constraint))
    return [c for c in found if c.contype in contypes]


def not_null_constraints(node: ast.AlterTableStmt) -> list[tuple[str, ast.Constraint]]:
    """``(column, constraint)`` for each ``ADD CONSTRAINT name NOT NULL column`` (PG 18).

    The inline ``NOT NULL`` of ``ADD COLUMN`` has no key column and is not included.
    """
    found: list[tuple[str, ast.Constraint]] = []
    for constraint in added_constraints(node, ConstrType.CONSTR_NOTNULL):
        keys = constraint.keys or ()
        if len(keys) == 1 and isinstance(keys[0], ast.String):
            found.append((str(keys[0].sval), constraint))
    return found
