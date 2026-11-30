from __future__ import annotations

from pathlib import Path

import pytest

from migrationguard.config.loader import ConfigError, find_config, load_settings
from migrationguard.config.models import Settings, SourceKind
from migrationguard.rules.severity import Severity


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_defaults_without_a_config_file(tmp_path: Path) -> None:
    loaded = load_settings(tmp_path)

    assert loaded.settings == Settings()
    assert loaded.config_file is None
    assert loaded.root == tmp_path.resolve()


def test_reads_tool_section_of_pyproject(tmp_path: Path) -> None:
    _write(
        tmp_path / "pyproject.toml",
        """
[project]
name = "app"

[tool.migrationguard]
pg_version = 15
fail_on = "warning"
source = "alembic"
exclude = ["migrations/versions/0001_*"]

[tool.migrationguard.rules]
MG011 = "off"
mg010 = "error"

[tool.migrationguard.alembic]
python = ".venv/bin/python"
""",
    )

    settings = load_settings(tmp_path).settings

    assert settings.pg_version == 15
    assert settings.fail_on == Severity.WARNING
    assert settings.source == SourceKind.ALEMBIC
    assert settings.exclude == ["migrations/versions/0001_*"]
    assert not settings.is_enabled("MG011")
    assert settings.severity_override("MG010") == Severity.ERROR  # Ids are case-insensitive.
    assert settings.severity_override("MG001") is None
    assert settings.alembic.python == ".venv/bin/python"


def test_config_is_found_from_a_subdirectory(tmp_path: Path) -> None:
    config = _write(tmp_path / "migrationguard.toml", "pg_version = 14\n")
    nested = tmp_path / "db" / "migrations"
    nested.mkdir(parents=True)

    loaded = load_settings(nested)

    assert loaded.config_file == config
    assert loaded.root == tmp_path.resolve()
    assert loaded.settings.pg_version == 14


def test_dedicated_file_wins_over_pyproject(tmp_path: Path) -> None:
    _write(tmp_path / "pyproject.toml", "[tool.migrationguard]\npg_version = 13\n")
    dedicated = _write(tmp_path / "migrationguard.toml", "pg_version = 16\n")

    assert find_config(tmp_path) == dedicated


def test_pyproject_without_the_section_is_skipped(tmp_path: Path) -> None:
    _write(tmp_path / "pyproject.toml", "[project]\nname = 'x'\n")

    assert find_config(tmp_path) != tmp_path / "pyproject.toml"


def test_cli_overrides_win_and_none_is_ignored(tmp_path: Path) -> None:
    _write(tmp_path / "migrationguard.toml", "pg_version = 14\nfail_on = 'warning'\n")

    settings = load_settings(tmp_path, overrides={"pg_version": 16, "fail_on": None}).settings

    assert settings.pg_version == 16
    assert settings.fail_on == Severity.WARNING


@pytest.mark.parametrize(
    ("toml", "message"),
    [
        ("[rules]\nMG777 = 'off'\n", "unknown rule id"),
        ("[rules]\nMG001 = 'loud'\n", "MG001"),
        ("pg_versoin = 15\n", "pg_versoin"),
        ("pg_version = 'seventeen'\n", "pg_version"),
        ("pg_version = [", "Cannot read"),
    ],
)
def test_invalid_config_raises_config_error(tmp_path: Path, toml: str, message: str) -> None:
    _write(tmp_path / "migrationguard.toml", toml)

    with pytest.raises(ConfigError, match=message):
        load_settings(tmp_path)


def test_explicit_config_file_must_exist(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_settings(tmp_path, config_file=tmp_path / "missing.toml")
