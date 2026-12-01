"""Online mode for ``check``: read the catalog and align the target PostgreSQL version."""

from __future__ import annotations

from rich.console import Console

from migrationguard.analysis.pg_versions import MAX_SUPPORTED_VERSION, MIN_SUPPORTED_VERSION
from migrationguard.catalog.introspector import introspect
from migrationguard.catalog.models import Catalog
from migrationguard.config.models import Settings


def with_catalog(
    database_url: str, settings: Settings, stderr: Console
) -> tuple[Catalog, Settings]:
    """Read the catalog (CatalogError on failure) and the settings to analyze with.

    The server's major version replaces the default ``pg_version``; one set explicitly in the
    config or on the command line is kept, with a warning when it differs.
    """
    catalog = introspect(database_url)
    server = catalog.major_version
    if "pg_version" in settings.model_fields_set:
        if settings.pg_version != server:
            stderr.print(
                f"[yellow]warning:[/] analyzing for PostgreSQL {settings.pg_version}, "
                f"but the database runs PostgreSQL {server}"
            )
        return catalog, settings
    supported = min(max(server, MIN_SUPPORTED_VERSION), MAX_SUPPORTED_VERSION)
    if supported != server:
        stderr.print(
            f"[yellow]warning:[/] PostgreSQL {server} is outside the supported range "
            f"{MIN_SUPPORTED_VERSION}-{MAX_SUPPORTED_VERSION}; analyzing as {supported}"
        )
    return catalog, settings.model_copy(update={"pg_version": supported})
