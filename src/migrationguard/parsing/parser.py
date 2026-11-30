"""Thin wrapper around pglast, which embeds the real PostgreSQL parser."""

from __future__ import annotations

from pglast import parse_sql
from pglast.parser import ParseError as PglastParseError

from migrationguard.parsing.locations import LineIndex
from migrationguard.parsing.statement import Statement


class SqlParseError(Exception):
    """Raised when the SQL is not valid PostgreSQL syntax."""

    def __init__(self, message: str, line: int, column: int) -> None:
        super().__init__(message)
        self.message = message
        self.line = line
        self.column = column


def parse(sql: str) -> list[Statement]:
    """Split ``sql`` into statements, keeping each one's original text and position."""
    index = LineIndex(sql)
    try:
        raw_statements = parse_sql(sql)
    except PglastParseError as error:
        message, offset = error.args[0], error.args[1]
        position = index.position(min(max(offset, 0), len(sql)))
        raise SqlParseError(str(message), position.line, position.column) from error

    statements: list[Statement] = []
    for raw in raw_statements:
        if raw.stmt is None:
            continue
        start = raw.stmt_location or 0
        # A length of 0 means "until the end of the input" (last statement without ';').
        end = start + raw.stmt_len if raw.stmt_len else len(sql)
        text = sql[start:end]
        # pglast already skips leading comments, but whitespace can remain in edge cases.
        stripped = text.lstrip()
        start += len(text) - len(stripped)
        position = index.position(start)
        statements.append(
            Statement(
                node=raw.stmt,
                sql=stripped.rstrip().rstrip(";").rstrip(),
                offset=start,
                line=position.line,
                column=position.column,
            )
        )
    return statements
