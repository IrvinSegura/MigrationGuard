"""Alembic: analyze the SQL that ``alembic upgrade --sql`` really generates.

The Python of each revision is executed by Alembic in offline mode inside the project's own
environment (its imports and settings), with a PostgreSQL URL so the dialect is right. No
database connection is opened.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from importlib.resources import files
from pathlib import Path
from typing import Any

from migrationguard.config.models import AlembicSettings
from migrationguard.sources.base import MigrationUnit, SourceChunk, SourceError
from migrationguard.sources.paths import display_path

ALEMBIC_INI = "alembic.ini"
_TIMEOUT_SECONDS = 300
_MARKER = re.compile(r"^-- Running upgrade (?P<start>.*?) -> (?P<end>\S+)\s*$", re.M)
_VENV_PYTHONS = (
    ".venv/Scripts/python.exe",
    ".venv/bin/python",
    "venv/Scripts/python.exe",
    "venv/bin/python",
)


def find_python(root: Path, settings: AlembicSettings) -> str:
    """The interpreter that can import the project: configured, then .venv, then this one."""
    if settings.python:
        configured = Path(settings.python)
        return str(configured if configured.is_absolute() else root / configured)
    for candidate in _VENV_PYTHONS:
        if (root / candidate).is_file():
            return str(root / candidate)
    return sys.executable


def revision_span(output: str, revision: str) -> tuple[int, int] | None:
    """Start and end offsets of the ``alembic upgrade --sql`` output of ``revision``."""
    markers = list(_MARKER.finditer(output))
    for index, marker in enumerate(markers):
        if marker.group("end") == revision:
            end = markers[index + 1].start() if index + 1 < len(markers) else len(output)
            return marker.end(), end
    return None


def revision_sql(output: str, revision: str) -> str:
    """The part of ``alembic upgrade --sql`` output that belongs to ``revision``."""
    span = revision_span(output, revision)
    return output[span[0] : span[1]] if span else ""


def revision_chunks(raw_chunks: list[list[Any]], span: tuple[int, int]) -> tuple[SourceChunk, ...]:
    """Chunks recorded by the runner that fall inside ``span``, relative to its start."""
    start, end = span
    return tuple(
        (offset - start, tuple(lines)) for offset, lines in raw_chunks if start <= offset < end
    )


def _run_alembic(root: Path, settings: AlembicSettings) -> list[dict[str, Any]]:
    runner = files("migrationguard.sources").joinpath("alembic_runner.py").read_text("utf-8")
    python = find_python(root, settings)
    with tempfile.TemporaryDirectory(prefix="migrationguard-") as temp_dir:
        out_path = Path(temp_dir) / "revisions.json"
        try:
            # Runs the analyzed project's own interpreter with a fixed argument list.
            completed = subprocess.run(
                [python, "-c", runner, str(root / ALEMBIC_INI), settings.database_url, out_path],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=_TIMEOUT_SECONDS,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise SourceError(f"Could not run Alembic with {python}: {error}") from error
        if completed.returncode != 0 or not out_path.is_file():
            output = (completed.stderr or completed.stdout).strip()
            hint = (
                "\nSet [tool.migrationguard.alembic] python to the interpreter of the "
                "project's environment (the one where Alembic and the app are installed)."
                if "ImportError" in output or "ModuleNotFoundError" in output
                else ""
            )
            raise SourceError(
                f"Alembic failed with {python} (exit {completed.returncode}).\n"
                + "\n".join(output.splitlines()[-5:])
                + hint
            )
        data: list[dict[str, Any]] = json.loads(out_path.read_text(encoding="utf-8"))
        return data


def load_alembic(root: Path, settings: AlembicSettings) -> list[MigrationUnit]:
    # Absolute, because Alembic runs with the project directory as its working directory.
    root = root.resolve()
    if not (root / ALEMBIC_INI).is_file():
        raise SourceError(f"No {ALEMBIC_INI} found in {root}")
    units: list[MigrationUnit] = []
    for entry in _run_alembic(root, settings):
        revision = entry["revision"]
        error = entry.get("error")
        path = root / entry["path"]  # Alembic may report it relative to its working directory.
        output = entry.get("sql", "")
        span = None if error else revision_span(output, revision)
        units.append(
            MigrationUnit(
                id=revision,
                source_file=display_path(path),
                sql=output[span[0] : span[1]] if span else "",
                # Alembic runs every revision inside a transaction (one for all, or one each).
                transactional=True,
                generated=True,
                unanalyzable_reason=error,
                chunks=revision_chunks(entry.get("chunks", []), span) if span else (),
                python_source=_read_source(path),
            )
        )
    return units


def _read_source(path: Path) -> str | None:
    """The revision's Python source, or None when it cannot be read (only .pyc shipped)."""
    try:
        return path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return None
