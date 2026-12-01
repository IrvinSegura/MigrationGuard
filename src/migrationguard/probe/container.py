"""Start the throwaway PostgreSQL the probe runs against, and connect to it."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager, suppress
from typing import Any

from migrationguard.probe.models import ProbeError

# psycopg.Connection; psycopg is an optional dependency, imported only when probe runs.
Connection = Any

INSTALL_HINT = "probe needs Docker and its extra: pip install 'migrationguard[probe]'"
APPLICATION_PREFIX = "migrationguard-probe"


def default_image(pg_version: int) -> str:
    return f"postgres:{pg_version}-alpine"


def psycopg_module() -> Any:
    try:
        import psycopg  # noqa: PLC0415 - optional dependency, only needed by probe
    except ImportError as error:
        raise ProbeError(INSTALL_HINT) from error
    return psycopg


@contextmanager
def postgres_container(image: str) -> Iterator[str]:
    """Run ``image`` for the duration of the block and yield its connection URL.

    The container is removed on exit, also on errors and Ctrl+C (testcontainers' reaper
    removes it if the process dies).
    """
    psycopg_module()
    try:
        from testcontainers.community.postgres import (  # noqa: PLC0415 - optional dependency
            PostgresContainer,
        )
    except ImportError as error:
        raise ProbeError(INSTALL_HINT) from error

    container = PostgresContainer(image, driver=None)
    try:
        container.start()
    except Exception as error:  # docker.errors.* and connection errors from the Docker SDK.
        container_cleanup(container)
        raise ProbeError(f"cannot start {image} with Docker: {error}") from error
    try:
        yield container.get_connection_url()
    finally:
        container_cleanup(container)


def container_cleanup(container: Any) -> None:
    with suppress(Exception):  # Best effort: the testcontainers reaper removes leftovers.
        container.stop()


def connect(url: str, role: str) -> Connection:
    """An autocommit connection whose application_name tells the monitor what it is."""
    return psycopg_module().connect(
        url, autocommit=True, application_name=f"{APPLICATION_PREFIX}/{role}"
    )
