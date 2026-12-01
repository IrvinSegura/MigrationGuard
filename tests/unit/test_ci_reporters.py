"""SARIF, GitHub annotation and Markdown output."""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from conftest import analyze_sql
from migrationguard.analysis.engine import AnalysisResult
from migrationguard.reporting.formats import (
    OutputFormat,
    ReportSpecError,
    parse_report_spec,
    render,
)
from migrationguard.reporting.github_reporter import annotation
from migrationguard.reporting.markdown_reporter import build_markdown
from migrationguard.reporting.sarif_reporter import build_sarif
from migrationguard.rules.base import Finding
from migrationguard.rules.severity import Severity

SQL = (
    "CREATE INDEX idx ON prices (product_id);\n"
    '-- migrationguard:ignore MG012 reason="nothing | dropped"\n'
    "ALTER TABLE prices ADD COLUMN note text;\n"
)


def _finding(**changes: object) -> Finding:
    values: dict[str, object] = {
        "rule_id": "MG001",
        "rule_name": "create-index-without-concurrently",
        "severity": Severity.ERROR,
        "message": "Blocks writes, 100% of them.",
        "suggestion": "Use CONCURRENTLY.",
        "message_es": "Bloquea las escrituras, el 100% de ellas.",
        "suggestion_es": "Usa CONCURRENTLY.",
        "file": str(Path("db") / "0001.sql"),
        "line": 3,
        "column": 1,
        "sql": "CREATE INDEX idx ON prices (product_id)",
    }
    values.update(changes)
    return Finding(**values)  # type: ignore[arg-type]


def test_sarif_has_rules_results_and_levels() -> None:
    sarif = build_sarif(analyze_sql(SQL))

    run = sarif["runs"][0]
    rules = run["tool"]["driver"]["rules"]
    assert sarif["version"] == "2.1.0"
    assert {"MG000", "MG001", "MG015", "MG999"} <= {rule["id"] for rule in rules}
    by_rule = {result["ruleId"]: result for result in run["results"]}
    assert set(by_rule) == {"MG001", "MG010", "MG998"}
    assert by_rule["MG001"]["level"] == "error"
    assert by_rule["MG010"]["level"] == "warning"
    assert by_rule["MG998"]["level"] == "note"
    for result in run["results"]:
        assert rules[result["ruleIndex"]]["id"] == result["ruleId"]
    region = by_rule["MG001"]["locations"][0]["physicalLocation"]["region"]
    assert region == {"startLine": 1, "startColumn": 1}
    assert "Fix:" in by_rule["MG001"]["message"]["text"]


def test_sarif_uses_forward_slashes() -> None:
    result = AnalysisResult(findings=[_finding()], units_analyzed=1)

    location = build_sarif(result)["runs"][0]["results"][0]["locations"][0]
    assert location["physicalLocation"]["artifactLocation"]["uri"] == "db/0001.sql"


def test_github_annotation_escapes_data_and_properties() -> None:
    line = annotation(_finding(message="Line one\nline two, 100%", rule_name="a:b,c"))

    assert line == (
        "::error file=db/0001.sql,line=3,col=1,title=MG001 a%3Ab%2Cc::"
        "Line one%0Aline two, 100%25 Fix: Use CONCURRENTLY."
    )


@pytest.mark.parametrize(
    ("severity", "command"),
    [(Severity.ERROR, "error"), (Severity.WARNING, "warning"), (Severity.INFO, "notice")],
)
def test_github_command_per_severity(severity: Severity, command: str) -> None:
    assert annotation(_finding(severity=severity)).startswith(f"::{command} ")


def test_generated_sql_findings_are_attached_to_the_top_of_the_file() -> None:
    finding = _finding(generated=True, line=40, column=3)

    line = annotation(finding)

    assert ",line=1,col=1," in line
    assert "(line 40 of the generated SQL)" in line


def test_markdown_table_escapes_pipes() -> None:
    markdown = build_markdown(analyze_sql(SQL))

    assert markdown.startswith("## MigrationGuard\n")
    assert "1 errors, 1 warnings and 1 infos in 1 migrations (0 suppressed)." in markdown
    assert "| :x: | MG001 `create-index-without-concurrently` | `inline.sql:1` |" in markdown
    assert 'reason="nothing \\| dropped"' in markdown


def test_markdown_without_findings() -> None:
    markdown = build_markdown(analyze_sql("SELECT 1;"))

    assert "No findings in 1 migrations (0 suppressed)." in markdown


@pytest.mark.parametrize("output_format", list(OutputFormat))
def test_every_format_renders(output_format: OutputFormat) -> None:
    out = io.StringIO()

    render(output_format, analyze_sql(SQL), out, color=False)

    assert "MG001" in out.getvalue()


def test_report_spec_parsing() -> None:
    assert parse_report_spec("sarif:out/a.sarif") == (OutputFormat.SARIF, Path("out/a.sarif"))
    # Only the first colon separates: Windows drive letters stay in the path.
    assert parse_report_spec("JSON:C:/tmp/a.json") == (OutputFormat.JSON, Path("C:/tmp/a.json"))
    with pytest.raises(ReportSpecError, match="FORMAT:PATH"):
        parse_report_spec("sarif")
    with pytest.raises(ReportSpecError, match="Unknown report format"):
        parse_report_spec("xml:a.xml")
