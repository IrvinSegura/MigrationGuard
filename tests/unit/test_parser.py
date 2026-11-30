from __future__ import annotations

import pytest
from pglast import ast

from migrationguard.parsing.parser import SqlParseError, parse


def test_splits_statements_with_line_and_column() -> None:
    sql = "-- header comment\nSELECT 1;\n\n  CREATE INDEX idx ON t (a);\n"

    statements = parse(sql)

    assert [s.sql for s in statements] == ["SELECT 1", "CREATE INDEX idx ON t (a)"]
    assert [(s.line, s.column) for s in statements] == [(2, 1), (4, 3)]
    assert isinstance(statements[1].node, ast.IndexStmt)


def test_last_statement_without_semicolon_is_kept() -> None:
    statements = parse("SELECT 1;\nSELECT 2")

    assert [s.sql for s in statements] == ["SELECT 1", "SELECT 2"]
    assert statements[1].line == 2


def test_positions_count_characters_not_bytes() -> None:
    sql = "COMMENT ON TABLE t IS 'año ñandú';\nSELECT 1;"

    statements = parse(sql)

    assert (statements[1].line, statements[1].column) == (2, 1)


def test_syntax_error_reports_line() -> None:
    with pytest.raises(SqlParseError) as info:
        parse("SELECT 1;\nCREATE TABLE t (id int;\n")

    assert info.value.line == 2
    assert "syntax error" in info.value.message


def test_empty_input_has_no_statements() -> None:
    assert parse("-- only a comment\n") == []
