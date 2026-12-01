"""Typer root application."""

from __future__ import annotations

from typing import Annotated

import typer

from migrationguard import __version__
from migrationguard.cli.check_command import check
from migrationguard.cli.probe_command import probe

app = typer.Typer(
    name="migrationguard",
    help="Detect PostgreSQL migrations that lock tables, rewrite them or break running code.",
    no_args_is_help=True,
    add_completion=False,
)


def _print_version(value: bool) -> None:
    if value:
        typer.echo(f"migrationguard {__version__}")
        raise typer.Exit()


@app.callback()
def root(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_print_version,
            is_eager=True,
            help="Show the version and exit.",
        ),
    ] = False,
) -> None:
    """Keep subcommands explicit (``migrationguard check``) even with a single command."""


app.command()(check)
app.command()(probe)


def main() -> None:
    app()
