"""Text and JSON reports of a probe, and the per-query timeline as CSV."""

from __future__ import annotations

import csv
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict
from rich.console import Console
from rich.markup import escape

from migrationguard import __version__
from migrationguard.i18n import Text, join
from migrationguard.probe.models import (
    LatencyStats,
    OperationReport,
    ProbeResult,
    QuerySample,
    StatementRun,
    Verdict,
)
from migrationguard.reporting.json_reporter import FindingModel
from migrationguard.rules.severity import Severity

SCHEMA_VERSION = 1
_MAX_STATEMENTS = 12
_MAX_FINDINGS = 5
_MAX_SQL_WIDTH = 72
_VERDICT_STYLE = {
    Verdict.SAFE: "bold green",
    Verdict.UNSAFE: "bold red",
    Verdict.FAILED: "bold red",
}


def format_ms(value: float | None) -> str:
    if value is None:
        return "-"
    return f"{value:.1f} ms" if value < 10 else f"{value:,.0f} ms"


def format_seconds(value: float) -> str:
    return f"{value:.2f} s" if value < 10 else f"{value:,.1f} s"


def _sql(text: str) -> str:
    line = " ".join(text.split())
    return line if len(line) <= _MAX_SQL_WIDTH else line[: _MAX_SQL_WIDTH - 3] + "..."


def _p99(operation: OperationReport) -> str:
    phases = (
        ("before", operation.before),
        ("during", operation.during),
        ("after", operation.after),
    )
    return ", ".join(f"{format_ms(stats.p99_ms)} {name}" for name, stats in phases if stats.count)


def context_line(result: ProbeResult) -> str:
    """Where and how the migration ran, in one line."""
    return context_text(result).en


def context_text(result: ProbeResult) -> Text:
    """``context_line`` in every language."""
    server = f"PostgreSQL {result.server_version} ({result.image})"
    parts = [Text(en=server, es=server)]
    if result.tables:
        parts.append(
            join(
                (
                    Text(
                        en=f"{t.name} {t.rows:,} rows" + (" (seed)" if t.seeded else ""),
                        es=f"{t.name} {t.rows:,} filas" + (" (de --seed)" if t.seeded else ""),
                    )
                    for t in result.tables
                ),
                ", ",
            )
        )
    parts.append(
        Text(
            en=f"{result.clients} load clients",
            es=f"{result.clients} clientes de carga",
        )
    )
    if result.long_transaction_seconds:
        seconds = f"{result.long_transaction_seconds:g} s"
        parts.append(
            Text(
                en=f"a {seconds} read transaction open",
                es=f"una transacción de lectura de {seconds} abierta",
            )
        )
    migration = format_seconds(result.migration_seconds)
    parts.append(Text(en=f"migration {migration}", es=f"migración {migration}"))
    return join(parts, "; ")


def verdict_reason(result: ProbeResult) -> str:
    return verdict_reason_text(result).en


def verdict_reason_text(result: ProbeResult) -> Text:
    """Why the verdict is what it is, in every language."""
    if result.error is not None:
        failed = result.statements[-1] if result.statements else None
        line = failed.line if failed and failed.line else None
        reason = Text(
            en=f"the migration failed{f' at line {line}' if line else ''}: {result.error}",
            es=f"la migración falló{f' en la línea {line}' if line else ''}: {result.error}",
        )
        if "lock timeout" in result.error:
            reason += Text(
                en=" (lock_timeout cut the wait short: retry the migration later)",
                es=" (lock_timeout cortó la espera: reintenta la migración más tarde)",
            )
        return reason
    worst = max(result.operations, key=lambda op: op.blocked_seconds, default=None)
    if worst is None or worst.blocked_seconds == 0:
        return Text(
            en="no query waited for the migration",
            es="ninguna consulta esperó a la migración",
        )
    over = result.verdict is Verdict.UNSAFE
    blocked = format_seconds(worst.blocked_seconds)
    limit = format_seconds(result.max_blocked_seconds)
    noun = worst.operation.noun_text
    return Text(
        en=f"{noun.en.lower()} were blocked for {blocked} "
        f"({'over' if over else 'within'} the {limit} limit)",
        es=f"las {noun.es.lower()} estuvieron bloqueadas {blocked} "
        f"({'por encima' if over else 'dentro'} del límite de {limit})",
    )


class ProbeTextReporter:
    def __init__(self, console: Console) -> None:
        self._console = console

    def render(self, result: ProbeResult) -> None:
        out = self._console.print
        out(
            f"[bold]Probe:[/] {escape(result.migration_file)} on PostgreSQL "
            f"{escape(result.server_version)} [dim]({escape(result.image)})[/]"
        )
        tables = "; ".join(
            f"{t.name} {t.rows:,} rows"
            + (" (referenced)" if t.referenced else "")
            + (" (seed)" if t.seeded else "")
            for t in result.tables
        )
        out(f"  [dim]Data:[/]       {escape(tables)}")
        operations = " and ".join(op.operation.value for op in result.operations)
        locked = ", ".join(result.operations[0].tables) if result.operations else ""
        out(
            f"  [dim]Load:[/]       {result.clients} clients ({operations} on {escape(locked)}), "
            f"{result.warmup_seconds:g} s warm-up"
        )
        if result.long_transaction_seconds:
            out(
                f"  [dim]Long read:[/]  a transaction held ACCESS SHARE for "
                f"{result.long_transaction_seconds:g} s while the migration started"
            )
        self._statements(result.statements, result.migration_seconds)
        if result.migration_lock_wait_seconds > 0:
            out(
                f"  [dim]Lock wait:[/]  the migration waited "
                f"{format_seconds(result.migration_lock_wait_seconds)} for its locks, and "
                "every conflicting query queued behind it"
            )
        if result.locks_observed:
            held = ", ".join(f"{mode} on {table}" for table, mode in result.locks_observed.items())
            out(f"  [dim]Locks:[/]      {escape(held)}")
        for operation in result.operations:
            self._operation(operation)
        style = _VERDICT_STYLE[result.verdict]
        verdict = result.verdict.value.upper()
        out(f"  Verdict: [{style}]{verdict}[/] - {escape(verdict_reason(result))}")
        self._findings(result)
        for note in result.notes:
            out(f"  [dim]Note: {escape(note.en)}[/]")

    def _statements(self, statements: Sequence[StatementRun], total: float) -> None:
        shown = [s for s in statements if s.line is not None or s.error is not None]
        count = len(shown)
        self._console.print(
            f"  [dim]Migration:[/]  {format_seconds(total)}, "
            f"{count} statement{'' if count == 1 else 's'}"
        )
        for statement in shown[:_MAX_STATEMENTS]:
            line = f"line {statement.line}" if statement.line else "-"
            lock = f" [dim]\\[{escape(statement.lock)}][/]" if statement.lock else ""
            error = " [red]failed[/]" if statement.error else ""
            self._console.print(
                f"    {format_seconds(statement.seconds):>8}  {line:<9} "
                f"[cyan]{escape(_sql(statement.sql))}[/]{lock}{error}"
            )
        if count > _MAX_STATEMENTS:
            self._console.print(f"    [dim]... {count - _MAX_STATEMENTS} more[/]")

    def _operation(self, operation: OperationReport) -> None:
        blocked = operation.blocked_seconds
        style = "red" if blocked > 0 else "green"
        count = operation.blocked_queries
        waited = f"; {count:,} {'query' if count == 1 else 'queries'} waited" if count else ""
        errors = operation.before.errors + operation.during.errors + operation.after.errors
        failed = f"; {errors:,} failed" if errors else ""
        label = f"{operation.operation.noun} blocked:"
        self._console.print(
            f"  {label:<16}[{style}]{format_seconds(blocked):>8}[/]  "
            f"[dim]({operation.operation.value} p99: {_p99(operation)}{waited}{failed})[/]"
        )
        if operation.first_error:
            self._console.print(f"    [dim]first error: {escape(operation.first_error)}[/]")

    def _findings(self, result: ProbeResult) -> None:
        findings = [f for f in result.findings if f.severity is not Severity.INFO]
        if not findings:
            return
        self._console.print("  [dim]Static analysis of the same migration:[/]")
        for finding in findings[:_MAX_FINDINGS]:
            self._console.print(
                f"    [bold]{finding.rule_id}[/] line {finding.line}: {escape(finding.suggestion)}"
            )
        if len(findings) > _MAX_FINDINGS:
            self._console.print(
                f"    [dim]... {len(findings) - _MAX_FINDINGS} more (migrationguard check)[/]"
            )


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True)


class LatencyModel(_Model):
    queries: int
    errors: int
    p50_ms: float | None
    p99_ms: float | None
    max_ms: float | None

    @classmethod
    def of(cls, stats: LatencyStats) -> LatencyModel:
        return cls(
            queries=stats.count,
            errors=stats.errors,
            p50_ms=stats.p50_ms,
            p99_ms=stats.p99_ms,
            max_ms=stats.max_ms,
        )


class OperationModel(_Model):
    operation: str
    tables: list[str]
    blocked_seconds: float
    blocked_queries: int
    before: LatencyModel
    during: LatencyModel
    after: LatencyModel
    first_error: str | None


class StatementModel(_Model):
    sql: str
    line: int | None
    seconds: float
    expected_lock: str | None
    error: str | None


class TableModel(_Model):
    name: str
    rows: int
    referenced: bool
    seeded: bool


class ProbeReport(_Model):
    schema_version: int = SCHEMA_VERSION
    kind: str = "probe"
    tool_version: str = __version__
    migration_id: str
    migration_file: str
    image: str
    server_version: str
    verdict: Verdict
    reason: str
    blocked_seconds: float
    max_blocked_seconds: float
    migration_seconds: float
    migration_lock_wait_seconds: float
    long_transaction_seconds: float
    error: str | None
    clients: int
    tables: list[TableModel]
    locks_observed: dict[str, str]
    statements: list[StatementModel]
    operations: list[OperationModel]
    findings: list[FindingModel]
    notes: list[str]


def build_probe_report(result: ProbeResult) -> ProbeReport:
    return ProbeReport(
        migration_id=result.migration_id,
        migration_file=result.migration_file,
        image=result.image,
        server_version=result.server_version,
        verdict=result.verdict,
        reason=verdict_reason(result),
        blocked_seconds=round(result.blocked_seconds, 3),
        max_blocked_seconds=result.max_blocked_seconds,
        migration_seconds=round(result.migration_seconds, 3),
        migration_lock_wait_seconds=round(result.migration_lock_wait_seconds, 3),
        long_transaction_seconds=result.long_transaction_seconds,
        error=result.error,
        clients=result.clients,
        tables=[
            TableModel(name=t.name, rows=t.rows, referenced=t.referenced, seeded=t.seeded)
            for t in result.tables
        ],
        locks_observed=dict(result.locks_observed),
        statements=[
            StatementModel(
                sql=s.sql,
                line=s.line,
                seconds=round(s.seconds, 4),
                expected_lock=s.lock,
                error=s.error,
            )
            for s in result.statements
        ],
        operations=[
            OperationModel(
                operation=op.operation.value,
                tables=list(op.tables),
                blocked_seconds=round(op.blocked_seconds, 3),
                blocked_queries=op.blocked_queries,
                before=LatencyModel.of(op.before),
                during=LatencyModel.of(op.during),
                after=LatencyModel.of(op.after),
                first_error=op.first_error,
            )
            for op in result.operations
        ],
        findings=[FindingModel.from_finding(f) for f in result.findings],
        notes=[note.en for note in result.notes],
    )


def write_timeline(path: Path, result: ProbeResult, queries: Sequence[QuerySample]) -> None:
    """One row per load query, times in seconds from the start of the migration.

    The migration itself is a row with operation MIGRATION, so a plot can shade its window.
    """
    origin = result.statements[0].start if result.statements else 0.0
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(["operation", "table", "start_s", "latency_ms", "error"])
        writer.writerow(["MIGRATION", "", "0.0000", f"{result.migration_seconds * 1000:.3f}", ""])
        for query in sorted(queries, key=lambda q: q.start):
            writer.writerow(
                [
                    query.operation.value,
                    query.table,
                    f"{query.start - origin:.4f}",
                    f"{query.latency_ms:.3f}",
                    query.error or "",
                ]
            )
