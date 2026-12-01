"""A probe as Markdown, for the job summary of a CI run or a PR comment."""

from __future__ import annotations

from migrationguard.probe.models import OperationReport, ProbeResult, Verdict
from migrationguard.probe.report import context_line, format_ms, format_seconds, verdict_reason
from migrationguard.reporting.locations import posix_path
from migrationguard.reporting.markdown_reporter import cell, code_span
from migrationguard.rules.severity import Severity

_ICONS = {
    Verdict.SAFE: ":white_check_mark:",
    Verdict.UNSAFE: ":x:",
    Verdict.FAILED: ":warning:",
}


def _blocked(operation: OperationReport) -> str:
    text = format_seconds(operation.blocked_seconds)
    return f"**{text}**" if operation.blocked_seconds > 0 else text


def _errors(operation: OperationReport) -> int:
    return operation.before.errors + operation.during.errors + operation.after.errors


def build_probe_markdown(result: ProbeResult) -> str:
    verdict = result.verdict
    lines = [
        f"## MigrationGuard probe: {code_span(posix_path(result.migration_file))}",
        "",
        f"{_ICONS[verdict]} **{verdict.value.upper()}**: {cell(verdict_reason(result))}",
        "",
        cell(context_line(result)),
        "",
    ]
    if result.operations:
        lines += [
            "| Load | Blocked | Queries that waited | p99 before | p99 during | p99 after "
            "| Errors |",
            "|---|---|---|---|---|---|---|",
        ]
        lines += [
            f"| {op.operation.noun} (`{op.operation.value}` on {cell(', '.join(op.tables))}) "
            f"| {_blocked(op)} | {op.blocked_queries:,} | {format_ms(op.before.p99_ms)} "
            f"| {format_ms(op.during.p99_ms)} | {format_ms(op.after.p99_ms)} "
            f"| {_errors(op):,} |"
            for op in result.operations
        ]
        lines.append("")
    statements = [s for s in result.statements if s.line is not None or s.error is not None]
    if statements:
        lines += ["| Line | Statement | Time | Expected lock |", "|---|---|---|---|"]
        lines += [
            f"| {s.line or '-'} | {code_span(s.sql)} | {format_seconds(s.seconds)}"
            f"{' (failed)' if s.error else ''} | {cell(s.lock or '-')} |"
            for s in statements
        ]
        lines.append("")
    if result.migration_lock_wait_seconds > 0:
        lines += [
            f"> The migration waited {format_seconds(result.migration_lock_wait_seconds)} for "
            "its locks, and every conflicting query queued behind it.",
            "",
        ]
    if result.locks_observed:
        held = ", ".join(
            f"{cell(mode)} on {code_span(table)}" for table, mode in result.locks_observed.items()
        )
        lines += [f"Locks seen: {held}.", ""]
    findings = [f for f in result.findings if f.severity is not Severity.INFO]
    if findings:
        lines.append("Static analysis of the same migration:")
        lines.append("")
        lines += [
            f"- **{f.rule_id}** line {f.line}: {cell(f.message)} {cell(f.suggestion)}"
            for f in findings
        ]
        lines.append("")
    lines += [f"_Note: {cell(note.en)}_" for note in result.notes]
    return "\n".join(lines).rstrip() + "\n"
