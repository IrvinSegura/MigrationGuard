"""Common model shared by every migration source."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path

from migrationguard.i18n import Text

# A chunk of generated SQL: its offset in ``MigrationUnit.sql`` and the lines of the source
# file on the call stack that produced it, innermost first (empty when the tool wrote it).
SourceChunk = tuple[int, tuple[int, ...]]


class SourceError(Exception):
    """Raised when migrations cannot be read or generated (exit code 2)."""


@dataclass(frozen=True)
class MigrationUnit:
    id: str
    source_file: Path
    sql: str
    # The tool wraps the unit in a transaction (Alembic, Flyway); plain psql files do not.
    transactional: bool
    # SQL produced by a tool (alembic --sql), so line numbers refer to that SQL, not the file.
    generated: bool = False
    # Set when the SQL could not be produced offline; the unit is reported, not analyzed.
    unanalyzable_reason: str | None = None
    # Generated SQL only: where each chunk came from in the source file, sorted by offset.
    chunks: tuple[SourceChunk, ...] = ()
    # Generated SQL only: the Python source, for its ``# migrationguard:ignore`` comments.
    python_source: str | None = None
    # A transaction the tool keeps open on another connection while the unit runs (Flyway's
    # transactional lock). CREATE INDEX / REINDEX CONCURRENTLY wait for it forever.
    open_transaction_holder: Text | None = None

    def source_lines(self, offset: int) -> tuple[int, ...]:
        """Source-file lines (innermost first) of the code that wrote the SQL at ``offset``."""
        position = bisect_right(self.chunks, offset, key=lambda chunk: chunk[0]) - 1
        return self.chunks[position][1] if position >= 0 else ()

    def source_column(self, line: int) -> int:
        """Column of the first character of code on ``line`` of the Python source."""
        if self.python_source is None:
            return 1
        lines = self.python_source.splitlines()
        if not 1 <= line <= len(lines):
            return 1
        text = lines[line - 1]
        return len(text) - len(text.lstrip()) + 1


def read_sql_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")  # Tolerate a BOM from Windows editors.
    except (OSError, UnicodeDecodeError) as error:
        raise SourceError(f"Cannot read {path}: {error}") from error
