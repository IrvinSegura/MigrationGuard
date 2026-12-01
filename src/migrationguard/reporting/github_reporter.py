"""GitHub Actions workflow commands: each finding becomes an annotation on the PR diff."""

from __future__ import annotations

from typing import TextIO

from migrationguard.analysis.engine import AnalysisResult
from migrationguard.reporting.locations import file_position, full_message, posix_path
from migrationguard.rules.base import Finding
from migrationguard.rules.severity import Severity

_COMMANDS = {Severity.ERROR: "error", Severity.WARNING: "warning", Severity.INFO: "notice"}


def _escape_data(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_property(text: str) -> str:
    return _escape_data(text).replace(":", "%3A").replace(",", "%2C")


def annotation(finding: Finding) -> str:
    line, column = file_position(finding)
    title = f"{finding.rule_id} {finding.rule_name}"
    properties = ",".join(
        [
            f"file={_escape_property(posix_path(finding.file))}",
            f"line={line}",
            f"col={column}",
            f"title={_escape_property(title)}",
        ]
    )
    return f"::{_COMMANDS[finding.severity]} {properties}::{_escape_data(full_message(finding))}"


class GithubReporter:
    def __init__(self, out: TextIO) -> None:
        self._out = out

    def render(self, result: AnalysisResult) -> None:
        findings = sorted(result.findings, key=lambda f: (f.file, f.line, f.column, f.rule_id))
        for finding in findings:
            self._out.write(annotation(finding) + "\n")
        noun = "finding" if len(findings) == 1 else "findings"
        self._out.write(
            f"MigrationGuard: {len(findings)} {noun} in {result.units_analyzed} migrations, "
            f"{result.suppressed} suppressed\n"
        )
