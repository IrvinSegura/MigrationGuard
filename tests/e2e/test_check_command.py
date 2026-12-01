from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from conftest import FIXTURES
from migrationguard.cli.app import app
from migrationguard.cli.exit_codes import ExitCode

runner = CliRunner()


def _write(tmp_path: Path, name: str, sql: str) -> Path:
    path = tmp_path / name
    path.write_text(sql, encoding="utf-8")
    return path


def test_reports_finding_with_line_and_fix(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "0001-add-index.sql",
        "-- add an index\n\nCREATE INDEX idx_prices_product ON prices (product_id);\n",
    )

    result = runner.invoke(app, ["check", "--no-color", str(path)])

    assert result.exit_code == ExitCode.FINDINGS
    assert "3:1" in result.output
    assert "MG001 create-index-without-concurrently" in result.output
    assert 'Lock: SHARE on "prices"' in result.output
    assert "Fix: Use CREATE INDEX CONCURRENTLY" in result.output
    assert "1 finding (1 error) in 1 migration" in result.output


def test_clean_migration_exits_zero(tmp_path: Path) -> None:
    path = _write(tmp_path, "0002-safe.sql", "CREATE INDEX CONCURRENTLY i ON t (a);\n")

    result = runner.invoke(app, ["check", "--no-color", str(path)])

    assert result.exit_code == ExitCode.OK
    assert "No findings in 1 migration" in result.output


def test_directory_is_scanned_recursively(tmp_path: Path) -> None:
    (tmp_path / "nested").mkdir()
    _write(tmp_path, "a.sql", "CREATE INDEX i ON t (a);")
    _write(
        tmp_path / "nested", "b.sql", "ALTER TABLE t ADD COLUMN id uuid DEFAULT gen_random_uuid();"
    )

    result = runner.invoke(app, ["check", "--no-color", str(tmp_path)])

    assert result.exit_code == ExitCode.FINDINGS
    # MG001 in a.sql; MG003 and MG010 (no lock_timeout) in nested/b.sql.
    assert "3 findings (2 errors, 1 warning) in 2 migrations" in result.output


def test_fail_on_threshold_is_respected(tmp_path: Path) -> None:
    # Only a warning: MG011 drop-column (lock_timeout is set, so MG010 stays quiet).
    path = _write(tmp_path, "a.sql", "SET lock_timeout = '5s';\nALTER TABLE t DROP COLUMN c;")

    on_error = runner.invoke(app, ["check", "--fail-on", "error", str(path)])
    on_warning = runner.invoke(app, ["check", "--fail-on", "warning", str(path)])

    assert on_error.exit_code == ExitCode.OK
    assert on_warning.exit_code == ExitCode.FINDINGS


def test_parse_error_exits_three(tmp_path: Path) -> None:
    path = _write(tmp_path, "broken.sql", "CREATE TABLE t (id int;")

    result = runner.invoke(app, ["check", "--no-color", str(path)])

    assert result.exit_code == ExitCode.PARSE_ERROR
    assert "MG000 parse-error" in result.output


def test_missing_path_is_usage_error(tmp_path: Path) -> None:
    result = runner.invoke(app, ["check", str(tmp_path / "nope.sql")])

    assert result.exit_code == ExitCode.USAGE_ERROR


def test_version_flag() -> None:
    result = runner.invoke(app, ["--version"])

    assert result.exit_code == 0
    assert result.output.startswith("migrationguard ")


def test_json_format(tmp_path: Path) -> None:
    path = _write(tmp_path, "a.sql", "CREATE INDEX i ON t (a);")

    result = runner.invoke(app, ["check", "--format", "json", str(path)])

    report = json.loads(result.output)
    assert result.exit_code == ExitCode.FINDINGS
    assert [f["rule_id"] for f in report["findings"]] == ["MG001"]


def test_config_turns_rules_off_and_changes_severity(tmp_path: Path) -> None:
    _write(
        tmp_path,
        "migrationguard.toml",
        'fail_on = "warning"\n[rules]\nMG001 = "off"\nMG011 = "error"\n',
    )
    _write(tmp_path, "a.sql", "SET lock_timeout = '1s';\nCREATE INDEX i ON t (a);")
    _write(tmp_path, "b.sql", "SET lock_timeout = '1s';\nALTER TABLE t DROP COLUMN c;")

    result = runner.invoke(app, ["check", "--format", "json", str(tmp_path)])

    report = json.loads(result.output)
    assert [(f["rule_id"], f["severity"]) for f in report["findings"]] == [("MG011", "error")]
    assert result.exit_code == ExitCode.FINDINGS


def test_cli_option_overrides_config(tmp_path: Path) -> None:
    _write(tmp_path, "migrationguard.toml", 'fail_on = "warning"\n')
    _write(tmp_path, "a.sql", "SET lock_timeout = '1s';\nALTER TABLE t DROP COLUMN c;")

    result = runner.invoke(app, ["check", "--fail-on", "error", str(tmp_path)])

    assert result.exit_code == ExitCode.OK


def test_invalid_config_is_usage_error(tmp_path: Path) -> None:
    _write(tmp_path, "migrationguard.toml", "[rules]\nMG777 = 'off'\n")
    _write(tmp_path, "a.sql", "SELECT 1;")

    result = runner.invoke(app, ["check", str(tmp_path)])

    assert result.exit_code == ExitCode.USAGE_ERROR
    assert "MG777" in result.output


def test_flyway_project_is_detected() -> None:
    result = runner.invoke(app, ["check", "--format", "json", str(FIXTURES / "flyway_project")])

    report = json.loads(result.output)
    assert report["summary"]["migrations"] == 6
    # V2 runs CONCURRENTLY outside a transaction with Flyway's default lock: MG017.
    rule_ids = sorted(f["rule_id"] for f in report["findings"])
    assert rule_ids == ["MG001", "MG002", "MG011", "MG017"]


def _spring_project(tmp_path: Path) -> Path:
    resources = tmp_path / "src" / "main" / "resources"
    location = resources / "db" / "migration"
    location.mkdir(parents=True)
    _write(location, "V1__create.sql", "CREATE TABLE t (a int);\n")
    _write(location, "V2__index.sql", "CREATE INDEX CONCURRENTLY t_a_idx ON t (a);\n")
    return resources


def test_flyway_concurrent_index_hangs_with_the_transactional_lock(tmp_path: Path) -> None:
    _spring_project(tmp_path)

    result = runner.invoke(app, ["check", "--no-color", str(tmp_path)])

    assert result.exit_code == ExitCode.FINDINGS
    assert "MG017" in result.output
    assert "MG002" not in result.output  # Flyway runs the script outside a transaction.


def test_flyway_concurrent_index_with_a_session_lock_is_safe(tmp_path: Path) -> None:
    resources = _spring_project(tmp_path)
    _write(
        resources,
        "application.yml",
        "spring:\n  flyway:\n    locations: classpath:db/migration\n"
        "    postgresql:\n      # session lock\n      transactional-lock: false\n",
    )

    result = runner.invoke(app, ["check", "--no-color", str(tmp_path)])

    assert result.exit_code == ExitCode.OK, result.output
    assert "No findings in 2 migrations" in result.output


def test_new_flyway_script_checked_alone(tmp_path: Path) -> None:
    script = _spring_project(tmp_path) / "db" / "migration" / "V2__index.sql"

    result = runner.invoke(app, ["check", "--no-color", str(script)])

    assert result.exit_code == ExitCode.FINDINGS
    assert "MG017" in result.output
    assert "1 finding (1 error) in 1 migration" in result.output


def test_reports_are_written_next_to_the_stdout_format(tmp_path: Path) -> None:
    path = _write(tmp_path, "a.sql", "CREATE INDEX i ON t (a);")
    sarif, markdown = tmp_path / "out" / "a.sarif", tmp_path / "summary.md"

    result = runner.invoke(
        app,
        [
            "check",
            "--format",
            "github",
            "--report",
            f"sarif:{sarif}",
            "--report",
            f"markdown:{markdown}",
            str(path),
        ],
    )

    assert result.exit_code == ExitCode.FINDINGS
    assert result.output.startswith("::error file=")
    assert json.loads(sarif.read_text(encoding="utf-8"))["runs"][0]["results"]
    assert "| :x: | MG001" in markdown.read_text(encoding="utf-8")


def test_bad_report_spec_is_usage_error(tmp_path: Path) -> None:
    path = _write(tmp_path, "a.sql", "SELECT 1;")

    result = runner.invoke(app, ["check", "--report", "xml:a.xml", str(path)])

    assert result.exit_code == ExitCode.USAGE_ERROR
    assert "Unknown report format" in result.output


def test_runs_as_a_module() -> None:
    import subprocess  # noqa: PLC0415
    import sys  # noqa: PLC0415

    completed = subprocess.run(
        [sys.executable, "-m", "migrationguard", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0
    assert completed.stdout.startswith("migrationguard ")
