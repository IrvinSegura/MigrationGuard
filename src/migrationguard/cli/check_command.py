"""``migrationguard check``: analyze migrations and report findings."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.markup import escape

from migrationguard.analysis.engine import analyze
from migrationguard.catalog.introspector import CatalogError
from migrationguard.catalog.models import Catalog
from migrationguard.cli.exit_codes import ExitCode, exit_code_for
from migrationguard.cli.online import with_catalog
from migrationguard.config.loader import ConfigError, load_settings
from migrationguard.config.models import SourceKind
from migrationguard.reporting.formats import (
    OutputFormat,
    ReportSpecError,
    parse_report_spec,
    render,
    write_report,
)
from migrationguard.rules.registry import enabled_rules
from migrationguard.rules.severity import Severity
from migrationguard.sources.base import SourceError
from migrationguard.sources.detector import load_units


def check(
    paths: Annotated[
        list[Path] | None,
        typer.Argument(
            help="Project directories (Alembic, Flyway) or SQL files and directories. "
            "Defaults to the current directory.",
            show_default=False,
        ),
    ] = None,
    source: Annotated[
        SourceKind | None,
        typer.Option("--source", help="Migration source; 'auto' detects it.  [default: auto]"),
    ] = None,
    output_format: Annotated[
        OutputFormat,
        typer.Option("--format", help="Output format printed to stdout."),
    ] = OutputFormat.TEXT,
    reports: Annotated[
        list[str] | None,
        typer.Option(
            "--report",
            metavar="FORMAT:PATH",
            help="Also write a report to a file, e.g. sarif:migrationguard.sarif. Repeatable.",
            show_default=False,
        ),
    ] = None,
    pg_version: Annotated[
        int | None,
        typer.Option("--pg-version", help="Target PostgreSQL major version.  [default: 17]"),
    ] = None,
    fail_on: Annotated[
        Severity | None,
        typer.Option(
            "--fail-on",
            help="Lowest severity that makes the command exit with 1.  [default: error]",
        ),
    ] = None,
    config: Annotated[
        Path | None,
        typer.Option(
            "--config",
            help="Config file. By default migrationguard.toml or pyproject.toml is searched "
            "upwards from the first path.",
        ),
    ] = None,
    database_url: Annotated[
        str | None,
        typer.Option(
            "--database-url",
            envvar="MIGRATIONGUARD_DATABASE_URL",
            help="Online mode: read table sizes and function volatility from this database "
            "(read-only) and adjust severities to them. Prefer the environment variable, so "
            "the password does not end up in the shell history.",
            show_default=False,
        ),
    ] = None,
    no_color: Annotated[
        bool,
        typer.Option("--no-color", help="Disable colored output."),
    ] = False,
) -> None:
    """Analyze PostgreSQL migrations and report statements that lock or rewrite tables."""
    stderr = Console(stderr=True)
    targets = paths or [Path()]
    try:
        report_files = [parse_report_spec(spec) for spec in reports or []]
        loaded = load_settings(
            targets[0],
            config_file=config,
            overrides={"source": source, "pg_version": pg_version, "fail_on": fail_on},
        )
        units = load_units(targets, loaded.settings, loaded.root)
    except (ConfigError, SourceError, ReportSpecError) as error:
        stderr.print(f"[red]error:[/] {escape(str(error))}")
        raise typer.Exit(code=ExitCode.USAGE_ERROR) from error

    settings = loaded.settings
    if not units:
        stderr.print("[yellow]warning:[/] no migrations found")
        raise typer.Exit(code=ExitCode.OK)

    catalog: Catalog | None = None
    if database_url:
        try:
            catalog, settings = with_catalog(database_url, settings, stderr)
        except CatalogError as error:
            stderr.print(f"[red]error:[/] {escape(str(error))}")
            raise typer.Exit(code=ExitCode.USAGE_ERROR) from error

    result = analyze(units, enabled_rules(settings), settings, catalog)
    for report_format, report_path in report_files:
        try:
            write_report(report_format, result, report_path)
        except OSError as error:
            stderr.print(f"[red]error:[/] cannot write {escape(str(report_path))}: {error}")
            raise typer.Exit(code=ExitCode.USAGE_ERROR) from error
    render(output_format, result, sys.stdout, color=not no_color)
    raise typer.Exit(code=exit_code_for(result, settings.fail_on))
