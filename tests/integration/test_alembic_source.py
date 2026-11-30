"""Runs real Alembic (offline mode) over tests/fixtures/alembic_project."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import FIXTURES
from migrationguard.analysis.engine import analyze
from migrationguard.config.models import AlembicSettings, Settings
from migrationguard.rules.registry import enabled_rules
from migrationguard.sources.alembic import find_python, load_alembic, revision_sql
from migrationguard.sources.detector import load_units

PROJECT = FIXTURES / "alembic_project"
# Lets a developer point the test at another environment that has Alembic installed.
PYTHON = os.environ.get("MIGRATIONGUARD_TEST_ALEMBIC_PYTHON") or sys.executable


@pytest.fixture(scope="module")
def alembic_settings() -> AlembicSettings:
    probe = subprocess.run(
        [PYTHON, "-c", "import alembic, sqlalchemy.sql"],
        capture_output=True,
        text=True,
        check=False,
    )
    if "DLL load failed" in probe.stderr:
        # Windows Application Control can block SQLAlchemy's compiled extension; CI is Linux.
        pytest.skip("SQLAlchemy's native extension is blocked on this machine")
    assert probe.returncode == 0, probe.stderr
    return AlembicSettings(python=PYTHON)


def test_each_revision_becomes_a_unit(alembic_settings: AlembicSettings) -> None:
    units = load_alembic(PROJECT, alembic_settings)

    assert [u.id for u in units] == ["0001", "0002", "0003", "0004", "0005", "0006"]
    assert all(u.transactional and u.generated for u in units)
    assert units[0].source_file.name == "0001_create_prices.py"
    assert "CREATE TABLE prices" in units[0].sql
    assert "alembic_version" not in units[0].sql.split("CREATE TABLE prices")[0]


def test_revision_that_reads_data_is_unanalyzable(alembic_settings: AlembicSettings) -> None:
    units = {u.id: u for u in load_alembic(PROJECT, alembic_settings)}

    assert units["0003"].unanalyzable_reason is not None
    assert units["0002"].unanalyzable_reason is None


def test_findings_for_the_fixture_project(alembic_settings: AlembicSettings) -> None:
    settings = Settings(alembic=alembic_settings)
    result = analyze(load_alembic(PROJECT, alembic_settings), enabled_rules(settings), settings)

    found = sorted((Path(f.file).name[:4], f.line, f.rule_id) for f in result.findings)
    # 0001: new table, index is safe. 0004: CONCURRENTLY inside autocommit_block(), no MG002.
    # 0005: two findings suppressed with Python comments, one stale suppression (MG998).
    # 0006: batch operations keep the line of each batch.* call; MG010 of line 12 suppressed.
    assert found == [
        ("0002", 11, "MG010"),
        ("0002", 12, "MG001"),
        ("0003", 1, "MG997"),
        ("0005", 19, "MG998"),
        ("0005", 21, "MG001"),
        ("0006", 13, "MG008"),
        ("0006", 13, "MG010"),
    ]
    assert result.suppressed == 3
    # Lines point into the revision files, not into the generated SQL.
    assert not any(f.generated for f in result.findings)


def test_statements_map_to_the_line_of_their_op_call(alembic_settings: AlembicSettings) -> None:
    units = {u.id: u for u in load_alembic(PROJECT, alembic_settings)}
    unit = units["0004"]
    offset = unit.sql.index("CREATE INDEX CONCURRENTLY")

    # The call starts on line 11 of 0004 and spans several lines.
    assert unit.source_lines(offset) == (11,)
    assert unit.python_source is not None
    assert "autocommit_block" in unit.python_source


def test_revision_sql_splits_on_markers() -> None:
    output = (
        "BEGIN;\nCREATE TABLE alembic_version (x int);\n"
        "-- Running upgrade  -> a1\n\nCREATE TABLE t (id int);\n\n"
        "-- Running upgrade a1 -> b2\n\nDROP TABLE t;\nCOMMIT;\n"
    )

    assert revision_sql(output, "a1").strip() == "CREATE TABLE t (id int);"
    assert revision_sql(output, "b2").strip() == "DROP TABLE t;\nCOMMIT;"
    assert revision_sql(output, "zz") == ""


def test_python_resolution(tmp_path: Path) -> None:
    assert find_python(tmp_path, AlembicSettings()) == sys.executable
    venv_python = tmp_path / ".venv" / "bin" / "python"
    venv_python.parent.mkdir(parents=True)
    venv_python.touch()
    assert find_python(tmp_path, AlembicSettings()) == str(venv_python)
    assert find_python(tmp_path, AlembicSettings(python="env/py")) == str(tmp_path / "env/py")


def test_revision_given_alone(alembic_settings: AlembicSettings) -> None:
    revision = PROJECT / "migrations" / "versions" / "0002_add_amount_index.py"
    settings = Settings(alembic=alembic_settings)

    [unit] = load_units([revision], settings, PROJECT)
    result = analyze([unit], enabled_rules(settings), settings)

    # The same findings as for the whole project, instead of a parse error on the Python file.
    assert sorted((f.line, f.rule_id) for f in result.findings) == [(11, "MG010"), (12, "MG001")]
