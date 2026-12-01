"""``migrationguard probe``: run a migration on a throwaway PostgreSQL under load."""

from __future__ import annotations

import sys
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.markup import escape

from migrationguard.cli.exit_codes import ExitCode
from migrationguard.config.loader import ConfigError, load_settings
from migrationguard.config.models import SourceKind
from migrationguard.parsing.parser import SqlParseError
from migrationguard.probe.container import default_image
from migrationguard.probe.formats import (
    ProbeFormat,
    parse_report_spec,
    render_probe,
    write_probe_report,
)
from migrationguard.probe.models import ProbeError, ProbeOptions, Verdict
from migrationguard.probe.plan import build_plan
from migrationguard.probe.report import write_timeline
from migrationguard.probe.runner import run_probe
from migrationguard.sources.base import SourceError
from migrationguard.sources.detector import load_units


def parse_table_rows(specs: list[str]) -> dict[str, int]:
    """``["prices=5000000"]`` -> ``{"prices": 5000000}``; ProbeError on a bad value."""
    rows: dict[str, int] = {}
    for spec in specs:
        table, separator, count = spec.partition("=")
        try:
            value = int(count.replace("_", "").replace(",", ""))
        except ValueError:
            value = -1
        if not separator or not table.strip() or value < 0:
            raise ProbeError(f"--table-rows expects TABLE=ROWS, got {spec!r}")
        rows[table.strip()] = value
    return rows


def probe(
    paths: Annotated[
        list[Path] | None,
        typer.Argument(
            help="Project directory (Alembic, Flyway) or SQL files and directories. The last "
            "migration is probed and the earlier ones are applied first.",
            show_default=False,
        ),
    ] = None,
    migration: Annotated[
        str | None,
        typer.Option(
            "--migration",
            help="Migration to probe: file name, Alembic revision or Flyway script name. "
            "[default: the last one]",
            show_default=False,
        ),
    ] = None,
    setup: Annotated[
        list[Path] | None,
        typer.Option(
            "--setup",
            help="SQL applied before the earlier migrations, e.g. a schema dump. Repeatable.",
            show_default=False,
        ),
    ] = None,
    seed: Annotated[
        list[Path] | None,
        typer.Option(
            "--seed",
            help="SQL that loads the data, instead of generated rows. Repeatable.",
            show_default=False,
        ),
    ] = None,
    rows: Annotated[
        int,
        typer.Option("--rows", min=0, help="Rows generated in each table the migration locks."),
    ] = 1_000_000,
    table_rows: Annotated[
        list[str] | None,
        typer.Option(
            "--table-rows",
            metavar="TABLE=ROWS",
            help="Rows for one table (also referenced ones). Repeatable.",
            show_default=False,
        ),
    ] = None,
    clients: Annotated[
        int,
        typer.Option(
            "--clients", min=1, max=16, help="Connections per operation (SELECT, INSERT) and table."
        ),
    ] = 2,
    warmup: Annotated[
        float, typer.Option("--warmup", min=0.5, help="Seconds of load before the migration.")
    ] = 3.0,
    cooldown: Annotated[
        float, typer.Option("--cooldown", min=0.5, help="Seconds of load after the migration.")
    ] = 2.0,
    long_transaction: Annotated[
        float,
        typer.Option(
            "--long-transaction",
            min=0,
            metavar="SECONDS",
            help="Hold a read transaction on the locked tables while the migration starts, "
            "like a slow report: shows the lock queue.",
        ),
    ] = 0.0,
    max_blocked: Annotated[
        float,
        typer.Option(
            "--max-blocked",
            min=0,
            help="Seconds of blocked reads or writes above which the verdict is UNSAFE.",
        ),
    ] = 1.0,
    timeout: Annotated[
        float,
        typer.Option("--timeout", min=1, help="Cancel the migration after this many seconds."),
    ] = 600.0,
    image: Annotated[
        str | None,
        typer.Option(
            "--image",
            help="PostgreSQL Docker image.  [default: postgres:<pg-version>-alpine]",
            show_default=False,
        ),
    ] = None,
    pg_version: Annotated[
        int | None,
        typer.Option("--pg-version", help="PostgreSQL major version.  [default: 17]"),
    ] = None,
    source: Annotated[
        SourceKind | None,
        typer.Option("--source", help="Migration source; 'auto' detects it.  [default: auto]"),
    ] = None,
    config: Annotated[
        Path | None,
        typer.Option("--config", help="Config file, as for check."),
    ] = None,
    output_format: Annotated[
        ProbeFormat,
        typer.Option("--format", help="Output format printed to stdout."),
    ] = ProbeFormat.TEXT,
    reports: Annotated[
        list[str] | None,
        typer.Option(
            "--report",
            metavar="FORMAT:PATH",
            help="Also write a report to a file, e.g. html:probe.html or "
            "markdown:summary.md. Repeatable.",
            show_default=False,
        ),
    ] = None,
    timeline: Annotated[
        Path | None,
        typer.Option(
            "--timeline",
            help="Write every load query (start, latency) to this CSV file, for plots.",
            show_default=False,
        ),
    ] = None,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored output."),
    ] = False,
) -> None:
    """Run a migration on a throwaway PostgreSQL under load and measure blocked queries.

    Starts PostgreSQL in Docker, applies the earlier migrations, fills the tables the
    migration locks, keeps SELECT and INSERT clients running on them and samples
    pg_stat_activity every 50 ms. Never connects to an existing database.
    """
    stderr = Console(stderr=True, no_color=no_color, highlight=False, soft_wrap=True)
    targets = paths or [Path()]

    def progress(message: str) -> None:
        stderr.print(f"[dim]{escape(message)}...[/]")

    try:
        report_files = [parse_report_spec(spec) for spec in reports or []]
        loaded = load_settings(
            targets[0],
            config_file=config,
            overrides={"source": source, "pg_version": pg_version},
        )
        settings = loaded.settings
        units = load_units(targets, settings, loaded.root, with_earlier=True)
        plan = build_plan(units, migration, setup or [])
        options = ProbeOptions(
            rows=rows,
            table_rows=parse_table_rows(table_rows or []),
            clients=clients,
            warmup_seconds=warmup,
            cooldown_seconds=cooldown,
            long_transaction_seconds=long_transaction,
            max_blocked_seconds=max_blocked,
            timeout_seconds=timeout,
            image=image or default_image(settings.pg_version),
            seed_files=tuple(seed or ()),
        )
        result, queries = run_probe(plan, settings, options, progress)
    except SqlParseError as error:
        stderr.print(f"[red]error:[/] invalid SQL at line {error.line}: {escape(error.message)}")
        raise typer.Exit(code=ExitCode.PARSE_ERROR) from error
    except (ConfigError, SourceError, ProbeError) as error:
        stderr.print(f"[red]error:[/] {escape(str(error))}")
        raise typer.Exit(code=ExitCode.USAGE_ERROR) from error

    files: list[tuple[Path, Callable[[], None]]] = [
        (path, partial(write_probe_report, report_format, result, path, queries))
        for report_format, path in report_files
    ]
    if timeline is not None:
        files.append((timeline, partial(write_timeline, timeline, result, queries)))
    for path, write in files:
        try:
            write()
        except OSError as error:
            stderr.print(f"[red]error:[/] cannot write {escape(str(path))}: {error}")
            raise typer.Exit(code=ExitCode.USAGE_ERROR) from error
    render_probe(output_format, result, sys.stdout, color=not no_color, queries=queries)
    raise typer.Exit(code=ExitCode.OK if result.verdict is Verdict.SAFE else ExitCode.FINDINGS)
