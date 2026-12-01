from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import replace
from pathlib import Path

import pytest

from conftest import analyze_sql
from migrationguard.i18n import Language, Text, join
from migrationguard.probe.chart import Panel, Point, latency_svg
from migrationguard.probe.formats import (
    ProbeFormat,
    parse_report_spec,
    render_probe,
    write_probe_report,
)
from migrationguard.probe.models import (
    LatencyStats,
    LoadedTable,
    Operation,
    OperationReport,
    ProbeError,
    ProbeResult,
    QuerySample,
    StatementRun,
    Verdict,
)
from migrationguard.probe.report import (
    format_ms,
    verdict_reason,
    verdict_reason_text,
    write_timeline,
)

FAST = LatencyStats(count=200, errors=0, p50_ms=1.0, p99_ms=3.7, max_ms=5.0)
SLOW = LatencyStats(count=4, errors=0, p50_ms=400.0, p99_ms=4_210.0, max_ms=4_210.0)


def _result(**changes: object) -> ProbeResult:
    result = ProbeResult(
        migration_id="index-blocking",
        migration_file="examples/probe/index-blocking.sql",
        image="postgres:17-alpine",
        server_version="17.11",
        tables=(LoadedTable("prices", 10_000_000), LoadedTable("products", 100_000, True)),
        clients=4,
        warmup_seconds=3.0,
        statements=(
            StatementRun(
                "CREATE INDEX idx ON prices (observed_at)", 2, 10.0, 14.2, "SHARE on prices"
            ),
        ),
        operations=(
            OperationReport(Operation.WRITE, ("prices",), FAST, SLOW, FAST, 4.2, 2),
            OperationReport(Operation.READ, ("prices",), FAST, FAST, FAST, 0.0, 0),
        ),
        migration_lock_wait_seconds=0.0,
        locks_observed={"prices": "SHARE"},
        long_transaction_seconds=0.0,
        max_blocked_seconds=1.0,
        findings=(),
    )
    return replace(result, **changes)  # type: ignore[arg-type]


def _text(result: ProbeResult) -> str:
    out = io.StringIO()
    render_probe(ProbeFormat.TEXT, result, out, color=False)
    return out.getvalue()


def test_milliseconds_are_readable() -> None:
    assert format_ms(3.71) == "3.7 ms"
    assert format_ms(4210.4) == "4,210 ms"
    assert format_ms(None) == "-"


def test_text_report_shows_blocked_time_and_verdict() -> None:
    text = _text(_result())

    assert "Probe: examples/probe/index-blocking.sql on PostgreSQL 17.11" in text
    assert "prices 10,000,000 rows; products 100,000 rows (referenced)" in text
    assert "4.20 s  line 2" in text
    assert "[SHARE on prices]" in text
    assert "Writes blocked:   4.20 s" in text
    assert "INSERT p99: 3.7 ms before, 4,210 ms during, 3.7 ms after; 2 queries waited" in text
    assert "Reads blocked:    0.00 s" in text
    assert "Verdict: UNSAFE - writes were blocked for 4.20 s (over the 1.00 s limit)" in text


def test_safe_result() -> None:
    quiet = OperationReport(Operation.WRITE, ("prices",), FAST, FAST, FAST, 0.0, 0)
    result = _result(operations=(quiet,))

    assert result.verdict is Verdict.SAFE
    assert "Verdict: SAFE - no query waited for the migration" in _text(result)


def test_lock_timeout_failure_suggests_a_retry() -> None:
    failed = StatementRun(
        "ALTER TABLE prices ADD COLUMN c int",
        3,
        0.0,
        1.0,
        "ACCESS EXCLUSIVE on prices",
        error="canceling statement due to lock timeout",
    )
    result = _result(
        statements=(failed,),
        error="canceling statement due to lock timeout",
        migration_lock_wait_seconds=1.0,
        long_transaction_seconds=5.0,
    )

    text = _text(result)

    assert result.verdict is Verdict.FAILED
    assert "failed" in text
    assert "a transaction held ACCESS SHARE for 5 s" in text
    assert "the migration waited 1.00 s for its locks" in text
    assert "failed at line 3: canceling statement due to lock timeout" in verdict_reason(result)
    assert "retry the migration later" in verdict_reason(result)


def test_json_report_is_versioned() -> None:
    out = io.StringIO()

    render_probe(ProbeFormat.JSON, _result(), out, color=False)
    report = json.loads(out.getvalue())

    assert report["schema_version"] == 1
    assert report["kind"] == "probe"
    assert report["verdict"] == "unsafe"
    assert report["blocked_seconds"] == 4.2
    assert report["operations"][0]["operation"] == "INSERT"
    assert report["operations"][0]["during"]["p99_ms"] == 4210.0
    assert report["statements"][0]["expected_lock"] == "SHARE on prices"


def test_timeline_is_relative_to_the_migration(tmp_path: Path) -> None:
    path = tmp_path / "out" / "timeline.csv"
    queries = [
        QuerySample(Operation.WRITE, "prices", 11.0, 14.5),
        QuerySample(Operation.READ, "prices", 9.5, 9.501, error="boom"),
    ]

    write_timeline(path, _result(), queries)

    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    assert [r["operation"] for r in rows] == ["MIGRATION", "SELECT", "INSERT"]
    assert rows[0]["latency_ms"] == "4200.000"
    assert rows[1]["start_s"] == "-0.5000"
    assert rows[1]["error"] == "boom"
    assert rows[2]["latency_ms"] == "3500.000"


def _render(output_format: ProbeFormat, result: ProbeResult, **kwargs: object) -> str:
    out = io.StringIO()
    render_probe(output_format, result, out, color=False, **kwargs)  # type: ignore[arg-type]
    return out.getvalue()


QUERIES = [
    QuerySample(Operation.WRITE, "prices", 9.0, 9.002),
    QuerySample(Operation.WRITE, "prices", 10.1, 14.3),
    QuerySample(Operation.WRITE, "prices", 15.0, 15.001, error="boom"),
    QuerySample(Operation.READ, "prices", 9.5, 9.501),
]


def test_markdown_summary_for_a_pull_request() -> None:
    text = _render(ProbeFormat.MARKDOWN, _result())

    assert text.startswith("## MigrationGuard probe: `examples/probe/index-blocking.sql`\n")
    assert ":x: **UNSAFE**: writes were blocked for 4.20 s (over the 1.00 s limit)" in text
    assert "PostgreSQL 17.11 (postgres:17-alpine); prices 10,000,000 rows" in text
    writes = "| Writes (`INSERT` on prices) | **4.20 s** | 2 | 3.7 ms | 4,210 ms | 3.7 ms | 0 |"
    assert writes in text
    assert "| Reads (`SELECT` on prices) | 0.00 s | 0 |" in text
    assert "| 2 | `CREATE INDEX idx ON prices (observed_at)` | 4.20 s | SHARE on prices |" in text
    assert "Locks seen: SHARE on `prices`." in text


def test_markdown_escapes_table_cells() -> None:
    statement = StatementRun("SELECT 'a|b' `x`", 1, 0.0, 0.1, None, error="bad | value")
    result = _result(
        statements=(statement,),
        error="bad | value",
        notes=(Text(en="one | two", es="uno | dos"),),
    )

    text = _render(ProbeFormat.MARKDOWN, result)

    assert ":warning: **FAILED**" in text
    assert r"bad \| value" in text
    assert r"`SELECT 'a\|b' 'x'` | 0.10 s (failed) | - |" in text
    assert r"_Note: one \| two_" in text


def test_safe_markdown() -> None:
    quiet = OperationReport(Operation.WRITE, ("prices",), FAST, FAST, FAST, 0.0, 0)

    text = _render(ProbeFormat.MARKDOWN, _result(operations=(quiet,)))

    assert ":white_check_mark: **SAFE**: no query waited for the migration" in text


def _both(es: str, en: str) -> str:
    """How the bilingual HTML report writes a text: Spanish first, then English."""
    return f'<span lang="es">{es}</span><span lang="en">{en}</span>'


def test_html_report_is_self_contained() -> None:
    page = _render(ProbeFormat.HTML, _result(), queries=QUERIES)

    assert page.startswith("<!doctype html>")
    assert "<title>INSEGURA: examples/probe/index-blocking.sql</title>" in page
    badge = _both("INSEGURA", "UNSAFE")
    assert f'<p class="verdict unsafe"><span class="badge">{badge}</span>' in page
    label = _both("Escrituras bloqueadas", "Writes blocked")
    assert f'<div class="stat danger"><div class="label">{label}</div>' in page
    assert '<tspan lang="en">INSERT latency on prices</tspan>' in page
    assert '<tspan lang="es">Latencia de SELECT en prices</tspan>' in page
    assert page.count("<svg") == 1
    assert "var(--mg-fail" in page  # The failed INSERT is drawn in red.
    assert "<script" not in page
    assert "http" not in page.replace("http://www.w3.org/2000/svg", "")


def test_html_escapes_values_from_the_migration() -> None:
    statement = StatementRun("SELECT '<script>'", 1, 10.0, 10.1, "SHARE on <t>")
    note = Text(en="<b>", es="<i>")
    page = _render(
        ProbeFormat.HTML, _result(statements=(statement,), notes=(note,)), queries=QUERIES
    )

    assert "<script>" not in page
    assert "SELECT &#x27;&lt;script&gt;&#x27;" in page
    assert "SHARE on &lt;t&gt;" in page
    assert _both("Nota: &lt;i&gt;", "Note: &lt;b&gt;") in page


def test_html_without_queries_has_no_chart() -> None:
    page = _render(ProbeFormat.HTML, _result())

    assert "<svg" not in page
    assert _both("Escrituras bloqueadas", "Writes blocked") in page


def test_chart_draws_one_panel_per_series() -> None:
    svg = latency_svg(
        [
            Panel("fast", [Point(-1.0, 2.0), Point(1.0, 3.0)], 2.0),
            Panel("blocked <x>", [Point(0.1, 1_500.0, failed=True)], 2.0),
            Panel("empty", [], 2.0),
        ],
        shared_scale=False,
    )

    assert svg.startswith("<svg")
    assert "blocked &lt;x&gt;" in svg
    assert "empty" not in svg
    assert svg.count("<line") == 3
    assert latency_svg([Panel("empty", [], 1.0)]) == ""


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ("html:out/probe.html", (ProbeFormat.HTML, Path("out/probe.html"))),
        ("Markdown:C:/tmp/summary.md", (ProbeFormat.MARKDOWN, Path("C:/tmp/summary.md"))),
    ],
)
def test_report_spec(spec: str, expected: tuple[ProbeFormat, Path]) -> None:
    assert parse_report_spec(spec) == expected


@pytest.mark.parametrize("spec", ["html", "html:", "sarif:out.sarif"])
def test_bad_report_spec(spec: str) -> None:
    with pytest.raises(ProbeError, match="report"):
        parse_report_spec(spec)


def test_write_report_creates_the_directory(tmp_path: Path) -> None:
    path = tmp_path / "reports" / "probe.html"

    write_probe_report(ProbeFormat.HTML, _result(), path, QUERIES)

    assert "<svg" in path.read_text(encoding="utf-8")


def test_html_opens_in_spanish_and_switches_to_english_without_scripts() -> None:
    page = _render(ProbeFormat.HTML, _result(), queries=QUERIES)

    assert '<html lang="es">' in page
    # The radio buttons come before <main>, so the CSS can hide the other language.
    switch, main = page.index('id="mg-lang-es"'), page.index("<main>")
    assert switch < main
    assert '<input type="radio" name="mg-lang" id="mg-lang-es" class="lang-input" checked' in page
    assert 'id="mg-lang-en" class="lang-input" aria-label="English"' in page
    assert '#mg-lang-es:checked ~ main [lang="en"] { display: none; }' in page
    assert '#mg-lang-en:checked ~ main [lang="es"] { display: none; }' in page
    assert '<label for="mg-lang-es" title="Español">ES</label>' in page
    assert "<script" not in page
    assert "onclick" not in page


def test_html_writes_every_text_in_both_languages() -> None:
    page = _render(ProbeFormat.HTML, _result(), queries=QUERIES)

    main = page[page.index("<main>") :]
    assert main.count('lang="es"') == main.count('lang="en"')
    assert _both("Carga", "Load") in page
    assert _both("Migración", "Migration") in page
    assert _both("Latencia durante la migración", "Latency during the migration") in page


def test_html_shows_rule_findings_in_both_languages() -> None:
    finding = analyze_sql("CREATE INDEX idx_prices ON prices (observed_at);").findings[0]
    page = _render(ProbeFormat.HTML, _result(findings=(finding,)), queries=QUERIES)

    assert "Corrección: Usa CREATE INDEX CONCURRENTLY" in page
    assert "Fix: Use CREATE INDEX CONCURRENTLY" in page
    assert "CREATE INDEX sobre &#x27;prices&#x27; mantiene un lock SHARE" in page


def test_text_get_and_join_follow_the_language() -> None:
    text = Text(en="Writes", es="Escrituras") + Text(en=" blocked", es=" bloqueadas")

    assert text.get(Language.EN) == "Writes blocked"
    assert text.get(Language.ES) == "Escrituras bloqueadas"


def test_verdict_reason_is_translated() -> None:
    reason = verdict_reason_text(_result())

    assert reason.en == "writes were blocked for 4.20 s (over the 1.00 s limit)"
    assert (
        reason.es == "las escrituras estuvieron bloqueadas 4.20 s (por encima del límite de 1.00 s)"
    )
    assert verdict_reason(_result()) == reason.en


def test_text_join_and_plus_only_take_texts() -> None:
    joined = join([Text(en="a", es="b"), Text(en="c", es="d")], ", ")

    assert joined == Text(en="a, c", es="b, d")
    with pytest.raises(TypeError):
        _ = Text(en="a", es="b") + "c"


def test_markdown_neutralizes_markdown_from_the_migration() -> None:
    table = "x<!--[ok](https://example.test)`"
    finding = analyze_sql(f'CREATE INDEX idx ON "{table}" (a);').findings[0]
    result = _result(
        migration_file="db/`x`.sql",
        error=f'relation "{table}" does not exist',
        locks_observed={table: "SHARE"},
        findings=(finding,),
    )

    text = _render(ProbeFormat.MARKDOWN, result)

    assert text.startswith("## MigrationGuard probe: `db/'x'.sql`\n")
    # Without escaped characters and code spans, nothing that GitHub would render is left.
    rendered = re.sub(r"`[^`]*`", "", re.sub(r"\\.", "", text))
    assert "<!--" not in rendered
    assert "[ok]" not in rendered
    assert r"x\<!--\[ok\](https://example.test)\`" in text


def test_html_escapes_findings_errors_and_the_file_name() -> None:
    payload = "<img src=x onerror=1>"
    finding = analyze_sql(f'CREATE INDEX idx ON "{payload}" (a);').findings[0]
    result = _result(
        migration_file=f"db/{payload}.sql",
        error=f"bad {payload}",
        locks_observed={payload: "SHARE"},
        findings=(finding,),
    )

    page = _render(ProbeFormat.HTML, result, queries=QUERIES)

    assert "<img" not in page
    assert "&lt;img src=x onerror=1&gt;" in page
