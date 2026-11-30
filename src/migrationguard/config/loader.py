"""Find and read ``migrationguard.toml`` or ``[tool.migrationguard]`` in ``pyproject.toml``."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from migrationguard.config.models import Settings

CONFIG_FILE = "migrationguard.toml"
PYPROJECT_FILE = "pyproject.toml"


class ConfigError(Exception):
    """Raised for unreadable or invalid configuration (exit code 2)."""


@dataclass(frozen=True)
class LoadedSettings:
    settings: Settings
    # Directory that relative paths in the config (exclude, locations...) are resolved from.
    root: Path
    config_file: Path | None


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as file:
            return tomllib.load(file)
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ConfigError(f"Cannot read {path}: {error}") from error


def _section(path: Path) -> dict[str, Any] | None:
    """The MigrationGuard table inside ``path``, or None if the file has none."""
    data = _read_toml(path)
    if path.name == PYPROJECT_FILE:
        tool = data.get("tool", {})
        section = tool.get("migrationguard") if isinstance(tool, dict) else None
        return section if isinstance(section, dict) else None
    return data


def find_config(start: Path) -> Path | None:
    """Walk up from ``start``; ``migrationguard.toml`` wins over ``pyproject.toml``."""
    directory = start if start.is_dir() else start.parent
    for candidate_dir in (directory, *directory.parents):
        dedicated = candidate_dir / CONFIG_FILE
        if dedicated.is_file():
            return dedicated
        pyproject = candidate_dir / PYPROJECT_FILE
        if pyproject.is_file() and _section(pyproject) is not None:
            return pyproject
    return None


def load_settings(
    start: Path, *, config_file: Path | None = None, overrides: dict[str, Any] | None = None
) -> LoadedSettings:
    """Merge the config file found from ``start`` with CLI ``overrides`` (None values skipped)."""
    path = config_file or find_config(start.resolve())
    values: dict[str, Any] = {}
    if path is not None:
        if not path.is_file():
            raise ConfigError(f"Config file not found: {path}")
        values = dict(_section(path) or {})
    values.update({key: value for key, value in (overrides or {}).items() if value is not None})
    try:
        settings = Settings.model_validate(values)
    except ValidationError as error:
        where = f" in {path}" if path else ""
        raise ConfigError(f"Invalid configuration{where}:\n{error}") from error
    if path is not None:
        root = path.resolve().parent
    else:
        resolved = start.resolve()
        root = resolved if resolved.is_dir() else resolved.parent
    return LoadedSettings(settings=settings, root=root, config_file=path)
