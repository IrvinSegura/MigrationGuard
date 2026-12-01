"""Reproduce the numbers in the README's "Resultados" section.

    uv run --extra probe python scripts/benchmarks.py --rows 5000000 --out benchmark-results

1. Static analysis speed: ``check`` over 500 generated migrations.
2. probe, before and after, for each pair in examples/probe: seconds of blocked reads and
   writes measured on a throwaway PostgreSQL in Docker.

It prints a Markdown table and writes, under --out, the JSON report and timeline of every
run, a terminal-style SVG of the CREATE INDEX pair and an SVG chart of its INSERT latency.
"""

from __future__ import annotations

import argparse
import csv
import io
import platform
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from rich.console import Console

from migrationguard.analysis.engine import analyze
from migrationguard.config.models import Settings
from migrationguard.probe.chart import Panel, Point, latency_svg
from migrationguard.probe.formats import ProbeFormat, render_probe
from migrationguard.probe.models import Operation, ProbeOptions, ProbeResult
from migrationguard.probe.plan import build_plan
from migrationguard.probe.report import (
    ProbeTextReporter,
    format_seconds,
    write_timeline,
)
from migrationguard.probe.runner import run_probe
from migrationguard.rules.registry import enabled_rules
from migrationguard.sources.raw_sql import load_raw_sql

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples" / "probe"
SCHEMA = EXAMPLES / "schema.sql"


@dataclass(frozen=True)
class Scenario:
    title: str
    before: str
    after: str
    long_transaction: float = 0.0


SCENARIOS = (
    Scenario("CREATE INDEX vs CONCURRENTLY", "index-blocking", "index-concurrently"),
    Scenario("SET NOT NULL vs validated CHECK", "not-null-blocking", "not-null-check"),
    Scenario("FOREIGN KEY vs NOT VALID + VALIDATE", "fk-blocking", "fk-not-valid"),
    Scenario(
        "ADD COLUMN volatile DEFAULT vs nullable column",
        "volatile-default-blocking",
        "volatile-default-nullable",
    ),
    Scenario(
        "ADD COLUMN behind a 10 s query vs lock_timeout",
        "add-column",
        "add-column-lock-timeout",
        long_transaction=10.0,
    ),
)

# A mix of risky and safe statements, so every rule family runs.
_MIGRATION = """\
SET lock_timeout = '5s';
CREATE INDEX idx_t{n}_a ON t{n} (a);
CREATE INDEX CONCURRENTLY idx_t{n}_b ON t{n} (b);
ALTER TABLE t{n} ADD COLUMN c{n} uuid DEFAULT gen_random_uuid();
ALTER TABLE t{n} ALTER COLUMN a SET NOT NULL;
ALTER TABLE t{n} ADD CONSTRAINT fk_{n} FOREIGN KEY (a) REFERENCES p (id) NOT VALID;
ALTER TABLE t{n} VALIDATE CONSTRAINT fk_{n};
-- migrationguard:ignore MG011 reason="benchmark"
ALTER TABLE t{n} DROP COLUMN legacy;
UPDATE t{n} SET b = a WHERE b IS NULL;
"""


def check_speed(count: int = 500) -> tuple[float, int]:
    """Seconds to parse and analyze ``count`` migrations, and the findings they produce."""
    with tempfile.TemporaryDirectory() as directory:
        for n in range(count):
            (Path(directory) / f"{n:04d}_migration.sql").write_text(
                _MIGRATION.format(n=n), encoding="utf-8"
            )
        start = time.perf_counter()
        units = load_raw_sql([Path(directory)])
        settings = Settings()
        result = analyze(units, enabled_rules(settings), settings)
        return time.perf_counter() - start, len(result.findings)


def probe(name: str, rows: int, long_transaction: float, out: Path) -> ProbeResult:
    # Relative paths, so the reports (and the SVG) do not show where the repository lives.
    examples = EXAMPLES.relative_to(Path.cwd()) if EXAMPLES.is_relative_to(Path.cwd()) else EXAMPLES
    plan = build_plan(load_raw_sql([examples / f"{name}.sql"]), None, [examples / SCHEMA.name])
    options = ProbeOptions(rows=rows, long_transaction_seconds=long_transaction)
    result, queries = run_probe(
        plan, Settings(), options, lambda message: print(f"  {message}...", file=sys.stderr)
    )
    write_timeline(out / f"{name}.csv", result, queries)
    with (out / f"{name}.json").open("w", encoding="utf-8") as file:
        render_probe(ProbeFormat.JSON, result, file, color=False)
    return result


def _blocked(result: ProbeResult, operation: Operation) -> str:
    report = next((op for op in result.operations if op.operation is operation), None)
    return format_seconds(report.blocked_seconds) if report else "-"


def _p99(result: ProbeResult) -> str:
    report = next(op for op in result.operations if op.operation is Operation.WRITE)
    value = report.during.p99_ms
    return "-" if value is None else f"{value:,.0f} ms"


def terminal_svg(results: list[ProbeResult], rows: int, path: Path) -> None:
    console = Console(record=True, width=118, file=io.StringIO(), highlight=False)
    for result in results:
        console.print(
            "[bold green]$[/] migrationguard probe --setup examples/probe/schema.sql "
            f"{result.migration_file} --rows {rows:_}"
        )
        ProbeTextReporter(console).render(result)
        console.print()
    console.save_svg(str(path), title="migrationguard probe")


def _read_inserts(path: Path, title: str) -> Panel:
    points: list[Point] = []
    migration = 0.0
    with path.open(encoding="utf-8") as file:
        for row in csv.DictReader(file):
            if row["operation"] == "MIGRATION":
                migration = float(row["latency_ms"]) / 1000
            elif row["operation"] == "INSERT":
                points.append(
                    Point(float(row["start_s"]), float(row["latency_ms"]), bool(row["error"]))
                )
    return Panel(title, points, migration)


def write_latency_svg(panels: list[tuple[str, Path]], path: Path) -> None:
    """INSERT latency over time, one panel per run, on the same scale to compare them."""
    svg = latency_svg([_read_inserts(csv_path, title) for title, csv_path in panels])
    path.write_text(svg, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rows", type=int, default=5_000_000)
    parser.add_argument("--out", type=Path, default=Path("benchmark-results"))
    parser.add_argument("--images", type=Path, help="Also write the SVGs here (docs/images).")
    parser.add_argument(
        "--only", help="Run only the scenario whose 'before' file is this, e.g. index-blocking."
    )
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    seconds, findings = check_speed()
    print(f"check: 500 migrations in {seconds:.2f} s ({findings} findings)", file=sys.stderr)

    lines = [
        f"Machine: {platform.system()} {platform.machine()}, Python {platform.python_version()}",
        f"Static analysis: 500 migrations in {seconds:.2f} s",
        "",
        "| Change | Migration | Writes blocked | Reads blocked | INSERT p99 during | Verdict |",
        "|---|---|---|---|---|---|",
    ]
    index_pair: list[ProbeResult] = []
    for scenario in SCENARIOS:
        if args.only and scenario.before != args.only:
            continue
        for name in (scenario.before, scenario.after):
            print(f"probe {name}", file=sys.stderr)
            result = probe(name, args.rows, scenario.long_transaction, args.out)
            if scenario.before == "index-blocking":
                index_pair.append(result)
            lines.append(
                f"| {scenario.title} | `{name}.sql` | {_blocked(result, Operation.WRITE)} | "
                f"{_blocked(result, Operation.READ)} | {_p99(result)} | "
                f"{result.verdict.value.upper()} |"
            )
    print("\n".join(lines))

    if len(index_pair) != 2:
        return  # The images show the CREATE INDEX pair only.
    images = [args.out] + ([args.images] if args.images else [])
    for directory in images:
        directory.mkdir(parents=True, exist_ok=True)
        terminal_svg(index_pair, args.rows, directory / "probe-create-index.svg")
        write_latency_svg(
            [
                ("INSERT latency during CREATE INDEX", args.out / "index-blocking.csv"),
                (
                    "INSERT latency during CREATE INDEX CONCURRENTLY",
                    args.out / "index-concurrently.csv",
                ),
            ],
            directory / "probe-insert-latency.svg",
        )


if __name__ == "__main__":
    main()
