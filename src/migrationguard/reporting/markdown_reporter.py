"""A Markdown summary, for the job summary page of a CI run or a PR comment."""

from __future__ import annotations

from collections import Counter
from typing import TextIO

from migrationguard.analysis.engine import AnalysisResult
from migrationguard.reporting.locations import posix_path
from migrationguard.reporting.risk_text import describe_risk
from migrationguard.rules.base import Finding
from migrationguard.rules.severity import Severity

_ICONS = {
    Severity.ERROR: ":x:",
    Severity.WARNING: ":warning:",
    Severity.INFO: ":information_source:",
}
_MAX_SQL_WIDTH = 80
# Text in a cell can come from the migration (table names, database errors), so the characters
# that would start a link, HTML (an unclosed <!-- hides the rest of the page), emphasis or a code
# span are escaped; a pipe would end the table cell.
_MARKDOWN_ESCAPES = str.maketrans({char: "\\" + char for char in "\\`*_[]<>|~"})


def cell(text: str) -> str:
    return " ".join(text.split()).translate(_MARKDOWN_ESCAPES)


def code_span(sql: str) -> str:
    text = " ".join(sql.split())
    if not text:
        return ""
    if len(text) > _MAX_SQL_WIDTH:
        text = text[: _MAX_SQL_WIDTH - 3] + "..."
    # A backtick would end the code span early; a pipe would end the table cell.
    return "`" + text.replace("`", "'").replace("|", "\\|") + "`"


def _location(finding: Finding) -> str:
    suffix = " (generated SQL)" if finding.generated else ""
    return f"`{posix_path(finding.file)}:{finding.line}`{suffix}"


def _problem(finding: Finding) -> str:
    size = describe_risk(finding)
    return cell(f"{finding.message} {size}" if size else finding.message)


def build_markdown(result: AnalysisResult) -> str:
    findings = sorted(result.findings, key=lambda f: (f.file, f.line, f.column, f.rule_id))
    lines = ["## MigrationGuard", ""]
    if not findings:
        lines.append(
            f"No findings in {result.units_analyzed} migrations ({result.suppressed} suppressed)."
        )
        return "\n".join(lines) + "\n"
    counts = Counter(f.severity for f in findings)
    lines += [
        f"{counts[Severity.ERROR]} errors, {counts[Severity.WARNING]} warnings and "
        f"{counts[Severity.INFO]} infos in {result.units_analyzed} migrations "
        f"({result.suppressed} suppressed).",
        "",
        "| | Rule | Location | Statement | Problem | Fix |",
        "|---|---|---|---|---|---|",
    ]
    lines += [
        f"| {_ICONS[f.severity]} | {f.rule_id} `{f.rule_name}` | {_location(f)} | "
        f"{code_span(f.sql)} | {_problem(f)} | {cell(f.suggestion)} |"
        for f in findings
    ]
    return "\n".join(lines) + "\n"


class MarkdownReporter:
    def __init__(self, out: TextIO) -> None:
        self._out = out

    def render(self, result: AnalysisResult) -> None:
        self._out.write(build_markdown(result))
