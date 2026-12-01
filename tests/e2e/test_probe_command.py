"""``migrationguard probe`` without Docker: argument handling, errors and exit codes."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from migrationguard.cli import probe_command
from migrationguard.cli.app import app
from migrationguard.cli.exit_codes import ExitCode
from migrationguard.cli.probe_command import parse_table_rows
from migrationguard.probe.models import (
    LatencyStats,
    Operation,
    OperationReport,
    ProbeError,
    ProbeOptions,
    ProbeResult,
    QuerySample,
)
from migrationguard.probe.plan import ProbePlan

runner = CliRunner()
STATS = LatencyStats(count=1, errors=0, p50_ms=1.0, p99_ms=1.0, max_ms=1.0)


def _migration(tmp_path: Path, sql: str = "CREATE INDEX i ON prices (a);\n") -> Path:
    path = tmp_path / "0001-index.sql"
    path.write_text(sql, encoding="utf-8")
    return path


def _result(blocked: float) -> ProbeResult:
    return ProbeResult(
        migration_id="0001-index",
        migration_file="0001-index.sql",
        image="postgres:17-alpine",
        server_version="17.11",
        tables=(),
        clients=2,
        warmup_seconds=3,
        statements=(),
        operations=(
            OperationReport(Operation.WRITE, ("prices",), STATS, STATS, STATS, blocked, 1),
        ),
        migration_lock_wait_seconds=0,
        locks_observed={},
        long_transaction_seconds=0,
        max_blocked_seconds=1.0,
        findings=(),
    )


class _FakeRun:
    def __init__(self, result: ProbeResult) -> None:
        self.result = result
        self.calls: list[tuple[ProbePlan, ProbeOptions]] = []

    def __call__(
        self, plan: ProbePlan, settings: Any, options: ProbeOptions, progress: Any
    ) -> tuple[ProbeResult, list[QuerySample]]:
        self.calls.append((plan, options))
        progress("Starting")
        return self.result, [QuerySample(Operation.WRITE, "prices", 0.0, 0.1)]


@pytest.mark.parametrize(("blocked", "code"), [(0.2, ExitCode.OK), (3.0, ExitCode.FINDINGS)])
def test_exit_code_follows_the_verdict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, blocked: float, code: ExitCode
) -> None:
    fake = _FakeRun(_result(blocked))
    monkeypatch.setattr(probe_command, "run_probe", fake)

    result = runner.invoke(app, ["probe", "--no-color", str(_migration(tmp_path))])

    assert result.exit_code == code, result.output
    assert "Writes blocked:" in result.output


def test_options_reach_the_runner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeRun(_result(0))
    monkeypatch.setattr(probe_command, "run_probe", fake)
    schema = tmp_path / "schema.sql"
    schema.write_text("CREATE TABLE prices (a int);", encoding="utf-8")
    timeline = tmp_path / "timeline.csv"

    result = runner.invoke(
        app,
        [
            "probe",
            "--setup",
            str(schema),
            "--rows",
            "500",
            "--table-rows",
            "prices=2_000",
            "--pg-version",
            "15",
            "--long-transaction",
            "4",
            "--timeline",
            str(timeline),
            str(_migration(tmp_path)),
        ],
    )

    assert result.exit_code == ExitCode.OK, result.output
    plan, options = fake.calls[0]
    assert [unit.id for unit in plan.setup] == ["schema"]
    assert options.rows == 500
    assert options.table_rows == {"prices": 2000}
    assert options.image == "postgres:15-alpine"
    assert options.long_transaction_seconds == 4
    assert timeline.read_text(encoding="utf-8").startswith("operation,table,start_s")


def test_bad_table_rows_is_a_usage_error(tmp_path: Path) -> None:
    result = runner.invoke(app, ["probe", "--table-rows", "prices", str(_migration(tmp_path))])

    assert result.exit_code == ExitCode.USAGE_ERROR
    assert "--table-rows expects TABLE=ROWS" in result.output


def test_parse_errors_stop_before_docker(tmp_path: Path) -> None:
    result = runner.invoke(app, ["probe", str(_migration(tmp_path, "CREATE TABLE ("))])

    assert result.exit_code == ExitCode.PARSE_ERROR
    assert "invalid SQL at line 1" in result.output


def test_unknown_migration_is_a_usage_error(tmp_path: Path) -> None:
    result = runner.invoke(app, ["probe", "--migration", "nope", str(_migration(tmp_path))])

    assert result.exit_code == ExitCode.USAGE_ERROR
    assert "'nope' not found" in result.output


def test_runner_errors_are_usage_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: Any) -> Any:
        raise ProbeError("cannot start postgres:17-alpine with Docker: not running")

    monkeypatch.setattr(probe_command, "run_probe", fail)

    result = runner.invoke(app, ["probe", str(_migration(tmp_path))])

    assert result.exit_code == ExitCode.USAGE_ERROR
    assert "with Docker: not running" in result.output


def test_json_format(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(probe_command, "run_probe", _FakeRun(replace(_result(3.0))))

    result = runner.invoke(app, ["probe", "--format", "json", str(_migration(tmp_path))])

    assert '"verdict": "unsafe"' in result.stdout


def test_table_rows_accept_separators() -> None:
    assert parse_table_rows(["a=1,000", "s.b=2_500"]) == {"a": 1000, "s.b": 2500}


def test_reports_are_written_next_to_stdout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probe_command, "run_probe", _FakeRun(_result(3.0)))
    html, summary = tmp_path / "out" / "probe.html", tmp_path / "summary.md"

    result = runner.invoke(
        app,
        [
            "probe",
            "--format",
            "markdown",
            "--report",
            f"html:{html}",
            "--report",
            f"markdown:{summary}",
            str(_migration(tmp_path)),
        ],
    )

    assert result.exit_code == ExitCode.FINDINGS, result.output
    assert result.stdout.startswith("## MigrationGuard probe: `0001-index.sql`")
    assert html.read_text(encoding="utf-8").startswith("<!doctype html>")
    assert summary.read_text(encoding="utf-8") == result.stdout


def test_bad_report_spec_stops_before_docker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = _FakeRun(_result(0))
    monkeypatch.setattr(probe_command, "run_probe", fake)

    result = runner.invoke(app, ["probe", "--report", "pdf:x.pdf", str(_migration(tmp_path))])

    assert result.exit_code == ExitCode.USAGE_ERROR
    assert "Unknown report format 'pdf'" in result.output
    assert not fake.calls


def test_unwritable_report_is_a_usage_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(probe_command, "run_probe", _FakeRun(_result(0)))
    blocker = tmp_path / "file"
    blocker.write_text("", encoding="utf-8")

    result = runner.invoke(
        app, ["probe", "--report", f"html:{blocker}/x.html", str(_migration(tmp_path))]
    )

    assert result.exit_code == ExitCode.USAGE_ERROR
    assert "cannot write" in result.output
