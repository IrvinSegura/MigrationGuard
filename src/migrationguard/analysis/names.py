"""Helpers to read identifiers out of pglast nodes."""

from __future__ import annotations

from pglast import ast


def table_name(relation: ast.RangeVar) -> str:
    """Return ``schema.table`` when a schema is given, otherwise just ``table``."""
    if relation.schemaname:
        return f"{relation.schemaname}.{relation.relname}"
    return str(relation.relname)


def qualified_names(names: tuple[ast.String, ...] | None) -> list[str]:
    """Turn a pglast name list (``('pg_catalog', 'int4')``) into plain strings."""
    return [str(part.sval) for part in names or ()]
