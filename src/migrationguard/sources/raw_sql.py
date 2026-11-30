"""Plain ``.sql`` files: one file is one migration unit."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from migrationguard.sources.base import MigrationUnit, SourceError, read_sql_file


def collect_sql_files(paths: Iterable[Path]) -> list[Path]:
    """Expand directories into their ``.sql`` files, sorted so output is stable."""
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            files.extend(sorted(path.rglob("*.sql")))
        elif path.is_file():
            files.append(path)
        else:
            raise SourceError(f"Path not found: {path}")
    return files


def load_raw_sql(paths: Iterable[Path]) -> list[MigrationUnit]:
    # psql runs plain files in autocommit mode unless the file opens its own BEGIN.
    return [
        MigrationUnit(id=file.stem, source_file=file, sql=read_sql_file(file), transactional=False)
        for file in collect_sql_files(paths)
    ]
