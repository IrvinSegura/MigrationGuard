"""PostgreSQL table-level lock modes and what each one blocks.

See https://www.postgresql.org/docs/current/explicit-locking.html
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

from pglast import ast
from pglast.enums import AlterTableType, ConstrType, ObjectType, ReindexObjectType

from migrationguard.analysis.names import qualified_names, table_name


class LockLevel(IntEnum):
    ACCESS_SHARE = 1
    ROW_SHARE = 2
    ROW_EXCLUSIVE = 3
    SHARE_UPDATE_EXCLUSIVE = 4
    SHARE = 5
    SHARE_ROW_EXCLUSIVE = 6
    EXCLUSIVE = 7
    ACCESS_EXCLUSIVE = 8

    @property
    def label(self) -> str:
        return self.name.replace("_", " ")


# Lock taken by everyday statements; a migration lock blocks them when the modes conflict.
_EVERYDAY_OPERATIONS: dict[str, LockLevel] = {
    "SELECT": LockLevel.ACCESS_SHARE,
    "SELECT FOR UPDATE": LockLevel.ROW_SHARE,
    "INSERT": LockLevel.ROW_EXCLUSIVE,
    "UPDATE": LockLevel.ROW_EXCLUSIVE,
    "DELETE": LockLevel.ROW_EXCLUSIVE,
}

_CONFLICTS: dict[LockLevel, frozenset[LockLevel]] = {
    LockLevel.ACCESS_SHARE: frozenset({LockLevel.ACCESS_EXCLUSIVE}),
    LockLevel.ROW_SHARE: frozenset({LockLevel.EXCLUSIVE, LockLevel.ACCESS_EXCLUSIVE}),
    LockLevel.ROW_EXCLUSIVE: frozenset(
        {
            LockLevel.SHARE,
            LockLevel.SHARE_ROW_EXCLUSIVE,
            LockLevel.EXCLUSIVE,
            LockLevel.ACCESS_EXCLUSIVE,
        }
    ),
    LockLevel.SHARE_UPDATE_EXCLUSIVE: frozenset(
        {
            LockLevel.SHARE_UPDATE_EXCLUSIVE,
            LockLevel.SHARE,
            LockLevel.SHARE_ROW_EXCLUSIVE,
            LockLevel.EXCLUSIVE,
            LockLevel.ACCESS_EXCLUSIVE,
        }
    ),
    LockLevel.SHARE: frozenset(
        {
            LockLevel.ROW_EXCLUSIVE,
            LockLevel.SHARE_UPDATE_EXCLUSIVE,
            LockLevel.SHARE_ROW_EXCLUSIVE,
            LockLevel.EXCLUSIVE,
            LockLevel.ACCESS_EXCLUSIVE,
        }
    ),
    LockLevel.SHARE_ROW_EXCLUSIVE: frozenset(
        {
            LockLevel.ROW_EXCLUSIVE,
            LockLevel.SHARE_UPDATE_EXCLUSIVE,
            LockLevel.SHARE,
            LockLevel.SHARE_ROW_EXCLUSIVE,
            LockLevel.EXCLUSIVE,
            LockLevel.ACCESS_EXCLUSIVE,
        }
    ),
    LockLevel.EXCLUSIVE: frozenset(set(LockLevel) - {LockLevel.ACCESS_SHARE}),
    LockLevel.ACCESS_EXCLUSIVE: frozenset(LockLevel),
}


def conflicts(held: LockLevel, requested: LockLevel) -> bool:
    return requested in _CONFLICTS[held]


def blocks(level: LockLevel) -> list[str]:
    """Return the everyday operations that must wait while ``level`` is held."""
    return [op for op, op_lock in _EVERYDAY_OPERATIONS.items() if conflicts(level, op_lock)]


@dataclass(frozen=True)
class RelationLock:
    relation: str
    level: LockLevel


# ALTER TABLE sub-commands that take less than ACCESS EXCLUSIVE (see the ALTER TABLE docs).
_ALTER_TABLE_LOCKS: dict[AlterTableType, LockLevel] = {
    AlterTableType.AT_SetStatistics: LockLevel.SHARE_UPDATE_EXCLUSIVE,
    AlterTableType.AT_SetOptions: LockLevel.SHARE_UPDATE_EXCLUSIVE,
    AlterTableType.AT_ResetOptions: LockLevel.SHARE_UPDATE_EXCLUSIVE,
    AlterTableType.AT_ClusterOn: LockLevel.SHARE_UPDATE_EXCLUSIVE,
    AlterTableType.AT_DropCluster: LockLevel.SHARE_UPDATE_EXCLUSIVE,
    AlterTableType.AT_ValidateConstraint: LockLevel.SHARE_UPDATE_EXCLUSIVE,
    AlterTableType.AT_AttachPartition: LockLevel.SHARE_UPDATE_EXCLUSIVE,
    AlterTableType.AT_EnableTrig: LockLevel.SHARE_ROW_EXCLUSIVE,
    AlterTableType.AT_EnableAlwaysTrig: LockLevel.SHARE_ROW_EXCLUSIVE,
    AlterTableType.AT_EnableReplicaTrig: LockLevel.SHARE_ROW_EXCLUSIVE,
    AlterTableType.AT_DisableTrig: LockLevel.SHARE_ROW_EXCLUSIVE,
    AlterTableType.AT_EnableTrigAll: LockLevel.SHARE_ROW_EXCLUSIVE,
    AlterTableType.AT_DisableTrigAll: LockLevel.SHARE_ROW_EXCLUSIVE,
    AlterTableType.AT_EnableTrigUser: LockLevel.SHARE_ROW_EXCLUSIVE,
    AlterTableType.AT_DisableTrigUser: LockLevel.SHARE_ROW_EXCLUSIVE,
}


def _alter_table_cmd_lock(cmd: ast.AlterTableCmd) -> LockLevel:
    definition = cmd.def_
    if cmd.subtype is None:
        return LockLevel.ACCESS_EXCLUSIVE
    if (
        cmd.subtype == AlterTableType.AT_AddConstraint
        and isinstance(definition, ast.Constraint)
        and definition.contype == ConstrType.CONSTR_FOREIGN
    ):
        return LockLevel.SHARE_ROW_EXCLUSIVE
    if cmd.subtype == AlterTableType.AT_DetachPartition and isinstance(
        definition, ast.PartitionCmd
    ):
        return (
            LockLevel.SHARE_UPDATE_EXCLUSIVE
            if definition.concurrent
            else LockLevel.ACCESS_EXCLUSIVE
        )
    return _ALTER_TABLE_LOCKS.get(cmd.subtype, LockLevel.ACCESS_EXCLUSIVE)


def _alter_table_locks(node: ast.AlterTableStmt) -> list[RelationLock]:
    if node.relation is None:
        return []
    table = table_name(node.relation)
    cmds = [cmd for cmd in node.cmds or () if isinstance(cmd, ast.AlterTableCmd)]
    if not cmds:
        return []
    locks = [RelationLock(table, max(_alter_table_cmd_lock(cmd) for cmd in cmds))]
    for cmd in cmds:  # A foreign key also locks the table it references.
        definition = cmd.def_
        constraints: list[ast.Constraint] = []
        if isinstance(definition, ast.Constraint):
            constraints.append(definition)
        elif isinstance(definition, ast.ColumnDef):
            constraints.extend(
                c for c in definition.constraints or () if isinstance(c, ast.Constraint)
            )
        locks.extend(
            RelationLock(table_name(c.pktable), LockLevel.SHARE_ROW_EXCLUSIVE)
            for c in constraints
            if c.contype == ConstrType.CONSTR_FOREIGN and c.pktable is not None
        )
    return locks


def has_option(options: tuple[ast.Node, ...] | None, name: str) -> bool:
    """True when a ``DefElem`` option list (VACUUM, REINDEX...) contains ``name``."""
    return any(isinstance(o, ast.DefElem) and o.defname == name for o in options or ())


def _reindex_locks(node: ast.ReindexStmt) -> list[RelationLock]:
    if node.relation is None:
        return []  # SCHEMA / DATABASE / SYSTEM: the affected tables are unknown statically.
    name = table_name(node.relation)
    if has_option(node.params, "concurrently"):
        return [RelationLock(name, LockLevel.SHARE_UPDATE_EXCLUSIVE)]
    if node.kind == ReindexObjectType.REINDEX_OBJECT_INDEX:
        return [RelationLock(name, LockLevel.ACCESS_EXCLUSIVE)]
    return [RelationLock(name, LockLevel.SHARE)]


def _drop_locks(node: ast.DropStmt) -> list[RelationLock]:
    if node.removeType not in (ObjectType.OBJECT_TABLE, ObjectType.OBJECT_INDEX):
        return []
    level = LockLevel.SHARE_UPDATE_EXCLUSIVE if node.concurrent else LockLevel.ACCESS_EXCLUSIVE
    return [
        RelationLock(".".join(qualified_names(names)), level)
        for names in node.objects or ()
        if isinstance(names, tuple)
    ]


def _single(relation: ast.RangeVar | None, level: LockLevel) -> list[RelationLock]:
    return [] if relation is None else [RelationLock(table_name(relation), level)]


def locks_for(node: ast.Node) -> list[RelationLock]:  # noqa: PLR0911 - one return per statement type
    """Table-level locks that ``node`` takes, as far as can be known without a database."""
    match node:
        case ast.AlterTableStmt():
            return _alter_table_locks(node)
        case ast.IndexStmt():
            level = LockLevel.SHARE_UPDATE_EXCLUSIVE if node.concurrent else LockLevel.SHARE
            return _single(node.relation, level)
        case ast.ReindexStmt():
            return _reindex_locks(node)
        case ast.DropStmt():
            return _drop_locks(node)
        case ast.RenameStmt():
            # Renaming an index only needs SHARE UPDATE EXCLUSIVE since PostgreSQL 12.
            level = (
                LockLevel.SHARE_UPDATE_EXCLUSIVE
                if node.renameType == ObjectType.OBJECT_INDEX
                else LockLevel.ACCESS_EXCLUSIVE
            )
            return _single(node.relation, level)
        case ast.TruncateStmt():
            return [
                RelationLock(table_name(r), LockLevel.ACCESS_EXCLUSIVE)
                for r in node.relations or ()
                if isinstance(r, ast.RangeVar)
            ]
        case ast.VacuumStmt():
            level = (
                LockLevel.ACCESS_EXCLUSIVE
                if has_option(node.options, "full")
                else LockLevel.SHARE_UPDATE_EXCLUSIVE
            )
            return [
                RelationLock(table_name(r.relation), level)
                for r in node.rels or ()
                if isinstance(r, ast.VacuumRelation) and r.relation is not None
            ]
        case ast.ClusterStmt():
            return _single(node.relation, LockLevel.ACCESS_EXCLUSIVE)
        case ast.RefreshMatViewStmt():
            level = LockLevel.EXCLUSIVE if node.concurrent else LockLevel.ACCESS_EXCLUSIVE
            return _single(node.relation, level)
        case ast.CreateTrigStmt():
            return _single(node.relation, LockLevel.SHARE_ROW_EXCLUSIVE)
        case ast.InsertStmt() | ast.UpdateStmt() | ast.DeleteStmt():
            return _single(node.relation, LockLevel.ROW_EXCLUSIVE)
        case _:
            return []
