"""Human-readable terminal output, grouped by file."""

from __future__ import annotations

from collections import Counter
from itertools import groupby

from rich.console import Console
from rich.markup import escape

from migrationguard.analysis.engine import AnalysisResult
from migrationguard.analysis.locks import blocks
from migrationguard.reporting.risk_text import describe_risk
from migrationguard.rules.base import Finding
from migrationguard.rules.severity import Severity

_SEVERITY_STYLE = {
    Severity.ERROR: "bold red",
    Severity.WARNING: "bold yellow",
    Severity.INFO: "bold blue",
}

_INDENT = " " * 8
_MAX_SQL_WIDTH = 120


def _one_line(sql: str) -> str:
    """Collapse a statement onto one line; ASCII only so legacy Windows consoles render it."""
    text = " ".join(sql.split())
    if not text.startswith(("--", "/*", "#")):  # Suppression comments are not statements.
        text += ";"
    if len(text) > _MAX_SQL_WIDTH:
        text = text[: _MAX_SQL_WIDTH - 3] + "..."
    return text


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


class TextReporter:
    def __init__(self, console: Console) -> None:
        self._console = console

    def render(self, result: AnalysisResult) -> None:
        findings = sorted(result.findings, key=lambda f: (f.file, f.line, f.column, f.rule_id))
        for file, group in groupby(findings, key=lambda f: f.file):
            file_findings = list(group)
            note = (
                " [dim](lines refer to the generated SQL)[/]"
                if any(f.generated for f in file_findings)
                else ""
            )
            self._console.print(f"[bold underline]{escape(file)}[/]{note}")
            for finding in file_findings:
                self._render_finding(finding)
            self._console.print()
        self._console.print(self._summary(result))

    def _render_finding(self, finding: Finding) -> None:
        style = _SEVERITY_STYLE[finding.severity]
        location = f"{finding.line}:{finding.column}"
        self._console.print(
            f"  [dim]{location:<6}[/] [{style}]{finding.severity.value:<7}[/] "
            f"[bold]{finding.rule_id}[/] {finding.rule_name}"
        )
        if finding.sql:
            self._console.print(f"{_INDENT}[cyan]{escape(_one_line(finding.sql))}[/]")
        self._console.print(f"{_INDENT}{escape(finding.message)}")
        if finding.lock is not None:
            blocked = ", ".join(blocks(finding.lock)) or "nothing common"
            tables = ", ".join(f'"{t}"' for t in finding.tables)
            self._console.print(
                f"{_INDENT}[dim]Lock:[/] {finding.lock.label} on {escape(tables)} "
                f"[dim]- blocks {blocked}[/]"
            )
        size = describe_risk(finding)
        if size is not None:
            self._console.print(f"{_INDENT}[dim]Size:[/] {escape(size)}")
        self._console.print(f"{_INDENT}[green]Fix:[/] {escape(finding.suggestion)}")

    @staticmethod
    def _summary(result: AnalysisResult) -> str:
        units = _plural(result.units_analyzed, "migration")
        suppressed = f", {result.suppressed} suppressed" if result.suppressed else ""
        if result.online_server_version is not None:
            major = result.online_server_version // 10000
            suppressed += f" (online: table sizes from PostgreSQL {major})"
        if not result.findings:
            return f"[green]No findings[/] in {units}{suppressed}"
        counts = Counter(f.severity for f in result.findings)
        parts = [
            _plural(counts[severity], severity.value)
            for severity in (Severity.ERROR, Severity.WARNING, Severity.INFO)
            if counts[severity]
        ]
        total = _plural(len(result.findings), "finding")
        return f"{total} ({', '.join(parts)}) in {units}{suppressed}"
