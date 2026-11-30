"""A single parsed SQL statement with its position in the source file."""

from __future__ import annotations

from dataclasses import dataclass

from pglast import ast


@dataclass(frozen=True)
class Statement:
    node: ast.Node
    sql: str
    offset: int
    line: int
    column: int
