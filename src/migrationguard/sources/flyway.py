"""Flyway: ``V<version>__<description>.sql`` in version order, then ``R__`` scripts.

Flyway wraps each script in a transaction on PostgreSQL, with two exceptions it applies itself:

- a ``<script>.sql.conf`` file with ``executeInTransaction``, which always wins;
- statements PostgreSQL refuses inside a transaction (``CREATE INDEX CONCURRENTLY``, ``VACUUM``
  and a few more): Flyway detects them and runs the script without a transaction. A script that
  mixes them with other statements fails, unless ``mixed`` is enabled, in which case the whole
  script runs without a transaction.

The detection follows Flyway's ``PostgreSQLParser``, on the parsed statements instead of its
regular expressions.

Flyway also holds its own lock in a transaction on another connection for the whole run
(``postgresql.transactional.lock``, on by default), which ``CREATE INDEX CONCURRENTLY`` waits
for forever. Each unit records that, for rule MG017.
"""

from __future__ import annotations

import re
from pathlib import Path

from pglast import ast
from pglast.enums import DiscardMode, ObjectType, ReindexObjectType

from migrationguard.config.models import FlywaySettings
from migrationguard.i18n import Text
from migrationguard.parsing.parser import SqlParseError, parse
from migrationguard.sources.base import MigrationUnit, SourceError, read_sql_file

DEFAULT_LOCATIONS = ("db/migration", "src/main/resources/db/migration", "sql")
CONFIG_FILES = ("flyway.conf", "conf/flyway.conf")

_VERSIONED = re.compile(r"^V(?P<version>\d+(?:[._]\d+)*)__(?P<description>.+)\.sql$", re.I)
_REPEATABLE = re.compile(r"^R__(?P<description>.+)\.sql$", re.I)
_LOCATIONS_KEY = re.compile(r"^\s*flyway\.locations\s*=\s*(?P<value>.+?)\s*$", re.M)
_MIXED_KEY = re.compile(r"^\s*flyway\.mixed\s*=\s*(?P<value>\w+)\s*$", re.M)
_TRANSACTIONAL_LOCK_KEY = re.compile(
    r"^\s*flyway\.postgresql\.transactional\.lock\s*=\s*(?P<value>\w+)\s*$", re.M
)
_SPRING_FILES = ("application.properties", "application.yml", "application.yaml")
_SPRING_DIRS = ("src/main/resources", ".")
_SPRING_TRANSACTIONAL_LOCK = "spring.flyway.postgresql.transactionallock"
TRANSACTIONAL_LOCK_HOLDER = Text(
    en="Flyway's lock transaction (postgresql.transactional.lock)",
    es="la transacción del lock de Flyway (postgresql.transactional.lock)",
)
_IN_TRANSACTION_KEY = re.compile(r"^\s*executeInTransaction\s*=\s*(?P<value>\w+)\s*$", re.M | re.I)
_REINDEX_OUTSIDE = {
    ReindexObjectType.REINDEX_OBJECT_SCHEMA,
    ReindexObjectType.REINDEX_OBJECT_SYSTEM,
    ReindexObjectType.REINDEX_OBJECT_DATABASE,
}
_ALWAYS_OUTSIDE = (
    ast.CreatedbStmt,
    ast.DropdbStmt,
    ast.CreateTableSpaceStmt,
    ast.DropTableSpaceStmt,
    ast.CreateSubscriptionStmt,
    ast.DropSubscriptionStmt,
    ast.AlterSystemStmt,
)


def _version_key(version: str) -> tuple[int, ...]:
    # Flyway compares versions part by part as numbers: 1.10 comes after 1.9.
    return tuple(int(part) for part in re.split(r"[._]", version))


def is_flyway_script(path: Path) -> bool:
    return bool(_VERSIONED.match(path.name) or _REPEATABLE.match(path.name))


def configured_locations(root: Path) -> list[Path]:
    """``filesystem:`` locations from flyway.conf, relative to ``root``."""
    for name in CONFIG_FILES:
        config = root / name
        if not config.is_file():
            continue
        match = _LOCATIONS_KEY.search(read_sql_file(config))
        if match is None:
            continue
        locations = []
        for entry in match.group("value").split(","):
            location = entry.strip()
            if location.startswith("classpath:"):
                location = "src/main/resources/" + location.removeprefix("classpath:")
            locations.append(root / location.removeprefix("filesystem:"))
        return locations
    return []


def find_locations(root: Path, settings: FlywaySettings) -> list[Path]:
    if settings.locations:
        return [root / location for location in settings.locations]
    configured = configured_locations(root)
    if configured:
        return configured
    defaults = [root / location for location in DEFAULT_LOCATIONS]
    found = [d for d in defaults if d.is_dir() and any(is_flyway_script(p) for p in d.rglob("*"))]
    # A directory that holds the scripts itself is also a location.
    if not found and any(is_flyway_script(p) for p in root.glob("*.sql")):
        found = [root]
    return found


def project_of(script: Path, settings: FlywaySettings) -> Path | None:
    """The Flyway project that holds ``script``, so a script checked alone keeps Flyway's rules.

    The farthest ancestor (up to the repository root) whose locations hold the script wins: that
    is where flyway.conf and Spring's application.yml live. A directory that only holds scripts
    itself is the project when nothing above it is.
    """
    if not is_flyway_script(script):
        return None
    target = script.resolve()
    project: Path | None = None
    itself: Path | None = None
    for directory in target.parents:
        for location in find_locations(directory, settings):
            if location.resolve() not in target.parents:
                continue
            if location.resolve() == directory:
                itself = itself or directory
            else:
                project = directory
        if (directory / ".git").exists():
            break
    return project or itself


def _config_value(root: Path, key: re.Pattern[str]) -> str | None:
    for name in CONFIG_FILES:
        config = root / name
        if config.is_file() and (match := key.search(read_sql_file(config))):
            return match.group("value")
    return None


def mixed_enabled(root: Path, settings: FlywaySettings) -> bool:
    """``mixed`` from the MigrationGuard config, else from flyway.conf; Flyway's default is off."""
    if settings.mixed is not None:
        return settings.mixed
    value = _config_value(root, _MIXED_KEY)
    return value is not None and value.lower() == "true"


def _relaxed(key: str) -> str:
    """Spring's relaxed binding: ``transactional-lock``, ``transactionalLock`` and
    ``transactional_lock`` are the same key."""
    return key.strip().lower().replace("-", "").replace("_", "")


def _yaml_values(text: str) -> dict[str, str]:
    """``{dotted.key: value}`` of the plain values in simple block YAML (no YAML parser needed).

    Enough for Spring Boot's application.yml: nested mappings and dotted keys. A later document
    (``---``) overrides an earlier one.
    """
    values: dict[str, str] = {}
    stack: list[tuple[int, str]] = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if stripped == "---":
            stack = []
            continue
        if not stripped or stripped.startswith(("#", "-")):
            continue
        key, separator, value = stripped.partition(":")
        if not separator:
            continue
        indent = len(raw) - len(raw.lstrip())
        while stack and stack[-1][0] >= indent:
            stack.pop()
        path = ".".join([*(name for _, name in stack), key])
        value = value.split(" #", 1)[0].strip()
        if value:
            values[_relaxed(path)] = value.strip("'\"")
        else:
            stack.append((indent, key))
    return values


def _properties_values(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", "!")):
            continue
        separator = min((i for i in (line.find("="), line.find(":")) if i >= 0), default=-1)
        if separator > 0:
            values[_relaxed(line[:separator])] = line[separator + 1 :].strip()
    return values


def spring_value(root: Path, key: str) -> str | None:
    """A Spring Boot property from application.properties/.yml under ``root``, if set."""
    for directory in _SPRING_DIRS:
        for name in _SPRING_FILES:
            path = root / directory / name
            if not path.is_file():
                continue
            text = read_sql_file(path)
            values = (
                _properties_values(text) if name.endswith(".properties") else _yaml_values(text)
            )
            if (value := values.get(_relaxed(key))) is not None:
                return value
    return None


def transactional_lock_enabled(root: Path, settings: FlywaySettings) -> bool:
    """Whether Flyway keeps its lock in a transaction: config, then Spring, then flyway.conf."""
    if settings.transactional_lock is not None:
        return settings.transactional_lock
    value = spring_value(root, _SPRING_TRANSACTIONAL_LOCK)
    if value is None:
        value = _config_value(root, _TRANSACTIONAL_LOCK_KEY)
    return value is None or value.lower() != "false"


def flyway_runs_outside_transaction(node: ast.Node) -> bool:
    """Whether Flyway detects ``node`` as a statement that cannot run in a transaction.

    ``ALTER TYPE ... ADD VALUE`` is one only before PostgreSQL 12, older than any version
    MigrationGuard supports.
    """
    match node:
        case ast.IndexStmt(concurrent=True):
            return True
        case ast.DropStmt(concurrent=True, removeType=ObjectType.OBJECT_INDEX):
            return True
        case ast.ReindexStmt(kind=kind):
            return kind in _REINDEX_OUTSIDE
        case ast.VacuumStmt(is_vacuumcmd=is_vacuum):
            return bool(is_vacuum)  # ANALYZE alone runs in a transaction.
        case ast.DiscardStmt(target=target):
            return target == DiscardMode.DISCARD_ALL
    return isinstance(node, _ALWAYS_OUTSIDE)


def _runs_in_transaction(script: Path, sql: str, *, mixed: bool) -> bool:
    config = script.with_name(script.name + ".conf")
    if config.is_file() and (match := _IN_TRANSACTION_KEY.search(read_sql_file(config))):
        return match.group("value").lower() != "false"
    try:
        outside = [flyway_runs_outside_transaction(stmt.node) for stmt in parse(sql)]
    except SqlParseError:
        return True  # The analysis reports the parse error itself.
    if not any(outside):
        return True
    # Mixed without ``mixed``: Flyway refuses the script. Keeping the transaction makes MG002
    # report the statement that cannot run in it.
    return not mixed and not all(outside)


def load_flyway(root: Path, settings: FlywaySettings) -> list[MigrationUnit]:
    locations = find_locations(root, settings)
    if not locations:
        raise SourceError(f"No Flyway migrations found under {root}")
    versioned: list[tuple[tuple[int, ...], Path]] = []
    repeatable: list[tuple[str, Path]] = []
    for location in locations:
        if not location.is_dir():
            raise SourceError(f"Flyway location not found: {location}")
        for script in location.rglob("*.sql"):
            if match := _VERSIONED.match(script.name):
                versioned.append((_version_key(match.group("version")), script))
            elif match := _REPEATABLE.match(script.name):
                repeatable.append((match.group("description").lower(), script))
            # Undo (U__) and other files are not part of a forward migration.
    ordered = [path for _, path in sorted(versioned)] + [path for _, path in sorted(repeatable)]
    mixed = mixed_enabled(root, settings)
    holder = TRANSACTIONAL_LOCK_HOLDER if transactional_lock_enabled(root, settings) else None
    units = []
    for script in ordered:
        sql = read_sql_file(script)
        units.append(
            MigrationUnit(
                id=script.name.removesuffix(".sql"),
                source_file=script,
                sql=sql,
                transactional=_runs_in_transaction(script, sql, mixed=mixed),
                open_transaction_holder=holder,
            )
        )
    return units
