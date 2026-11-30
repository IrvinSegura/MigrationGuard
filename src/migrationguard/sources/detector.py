"""Pick the right source for each path and load its migration units."""

from __future__ import annotations

from collections.abc import Iterable
from fnmatch import fnmatchcase
from pathlib import Path

from migrationguard.config.models import Settings, SourceKind
from migrationguard.sources.alembic import ALEMBIC_INI, load_alembic
from migrationguard.sources.base import MigrationUnit, SourceError
from migrationguard.sources.flyway import CONFIG_FILES, find_locations, load_flyway, project_of
from migrationguard.sources.raw_sql import load_raw_sql


def detect(path: Path, settings: Settings) -> SourceKind:
    """Alembic if there is an alembic.ini, Flyway if V__ scripts are found, else plain SQL."""
    if path.is_file():
        return SourceKind.SQL
    if (path / ALEMBIC_INI).is_file():
        return SourceKind.ALEMBIC
    if any((path / name).is_file() for name in CONFIG_FILES) or find_locations(
        path, settings.flyway
    ):
        return SourceKind.FLYWAY
    return SourceKind.SQL


def _load(path: Path, kind: SourceKind, settings: Settings) -> list[MigrationUnit]:
    if kind == SourceKind.ALEMBIC:
        return load_alembic(path, settings.alembic)
    if kind == SourceKind.FLYWAY:
        return load_flyway(path, settings.flyway)
    return load_raw_sql([path])


def is_excluded(unit: MigrationUnit, patterns: Iterable[str], root: Path) -> bool:
    """Match ``exclude`` globs against the path relative to the config root (``/`` separators)."""
    source = unit.source_file.resolve()
    try:
        relative = source.relative_to(root.resolve()).as_posix()
    except ValueError:
        relative = source.as_posix()
    return any(fnmatchcase(relative, pattern) for pattern in patterns)


def alembic_project_of(path: Path) -> Path | None:
    """The nearest directory above ``path`` with an alembic.ini, up to the repository root."""
    for directory in path.resolve().parents:
        if (directory / ALEMBIC_INI).is_file():
            return directory
        if (directory / ".git").exists():
            break
    return None


def _alembic_revision(path: Path, settings: Settings, *, with_earlier: bool) -> list[MigrationUnit]:
    """An Alembic revision given alone: its project generates the SQL, then it is picked out.

    Alembic needs the whole revision chain to generate one revision, so the project is loaded
    and every other revision is dropped (or, with ``with_earlier``, the later ones).
    """
    project = alembic_project_of(path)
    if project is None:
        raise SourceError(
            f"{path} is a Python file, but no {ALEMBIC_INI} was found above it; "
            "pass an Alembic project directory or SQL files"
        )
    units = load_alembic(project, settings.alembic)
    target = path.resolve()
    for index, unit in enumerate(units):
        if unit.source_file.resolve() == target:
            return units[: index + 1] if with_earlier else [unit]
    raise SourceError(f"{path} is not a revision of the Alembic project in {project}")


def _flyway_script(path: Path, settings: Settings, *, with_earlier: bool) -> list[MigrationUnit]:
    """A Flyway script given alone, loaded with its project so Flyway's rules apply to it."""
    project = project_of(path, settings.flyway)
    if project is None:
        return []
    # Relative to where the command runs, like a project directory given on the command line.
    if project.is_relative_to(Path.cwd().resolve()):
        project = project.relative_to(Path.cwd().resolve())
    units = load_flyway(project, settings.flyway)
    target = path.resolve()
    for index, unit in enumerate(units):
        if unit.source_file.resolve() == target:
            return units[: index + 1] if with_earlier else [unit]
    return []


def load_units(
    paths: Iterable[Path], settings: Settings, root: Path, *, with_earlier: bool = False
) -> list[MigrationUnit]:
    """The migration units of ``paths``.

    A Flyway script or an Alembic revision given alone is read as part of its project
    (transaction rules, Flyway's lock, the SQL Alembic generates); ``with_earlier`` also returns
    the migrations before it, for probe.
    """
    units: list[MigrationUnit] = []
    for path in paths:
        if not path.exists():
            raise SourceError(f"Path not found: {path}")
        if (
            path.is_file()
            and path.suffix == ".py"
            and settings.source in (SourceKind.AUTO, SourceKind.ALEMBIC)
        ):
            units.extend(_alembic_revision(path, settings, with_earlier=with_earlier))
            continue
        if path.is_file() and settings.source in (SourceKind.AUTO, SourceKind.FLYWAY):
            script = _flyway_script(path, settings, with_earlier=with_earlier)
            if script:
                units.extend(script)
                continue
        kind = settings.source if settings.source != SourceKind.AUTO else detect(path, settings)
        if kind in (SourceKind.ALEMBIC, SourceKind.FLYWAY) and path.is_file():
            raise SourceError(f"--source {kind} needs a project directory, not a file: {path}")
        units.extend(_load(path, kind, settings))
    return [unit for unit in units if not is_excluded(unit, settings.exclude, root)]
