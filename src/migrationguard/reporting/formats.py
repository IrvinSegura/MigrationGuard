"""Output formats and the reporter behind each one."""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import TextIO

from rich.console import Console

from migrationguard.analysis.engine import AnalysisResult
from migrationguard.reporting.github_reporter import GithubReporter
from migrationguard.reporting.json_reporter import JsonReporter
from migrationguard.reporting.markdown_reporter import MarkdownReporter
from migrationguard.reporting.sarif_reporter import SarifReporter
from migrationguard.reporting.text_reporter import TextReporter


class OutputFormat(StrEnum):
    TEXT = "text"
    JSON = "json"
    SARIF = "sarif"
    GITHUB = "github"
    MARKDOWN = "markdown"


class ReportSpecError(ValueError):
    """A ``--report`` value that is not ``FORMAT:PATH``."""


def parse_report_spec(spec: str) -> tuple[OutputFormat, Path]:
    """``sarif:out/report.sarif`` -> (SARIF, path). Splits on the first colon only."""
    name, separator, path = spec.partition(":")
    formats = ", ".join(f.value for f in OutputFormat)
    if not separator or not path:
        raise ReportSpecError(f"--report expects FORMAT:PATH, got {spec!r} (formats: {formats})")
    try:
        return OutputFormat(name.strip().lower()), Path(path)
    except ValueError as error:
        raise ReportSpecError(f"Unknown report format {name!r} (formats: {formats})") from error


def render(
    output_format: OutputFormat, result: AnalysisResult, out: TextIO, *, color: bool
) -> None:
    match output_format:
        case OutputFormat.TEXT:
            console = Console(file=out, no_color=not color, highlight=False, soft_wrap=True)
            TextReporter(console).render(result)
        case OutputFormat.JSON:
            JsonReporter(out).render(result)
        case OutputFormat.SARIF:
            SarifReporter(out).render(result)
        case OutputFormat.GITHUB:
            GithubReporter(out).render(result)
        case OutputFormat.MARKDOWN:
            MarkdownReporter(out).render(result)


def write_report(output_format: OutputFormat, result: AnalysisResult, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as file:
        render(output_format, result, file, color=False)
