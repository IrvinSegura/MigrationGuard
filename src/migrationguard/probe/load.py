"""Load clients: SELECT and INSERT in a loop against one table, timing every query."""

from __future__ import annotations

import threading
import time
from contextlib import suppress
from typing import Any

from migrationguard.probe.container import connect
from migrationguard.probe.models import Operation, QuerySample

# Pause between two queries of a client, so the load is steady instead of saturating the
# (often small) Docker VM, which would make the baseline latency noisy.
THINK_SECONDS = 0.01
# Each client inserts row indexes from its own range, so values never collide.
CLIENT_INDEX_STRIDE = 1_000_000


def role(operation: Operation, table: str) -> str:
    """application_name suffix; the monitor reads the operation and table back from it."""
    return f"{operation.name.lower()}/{table}"


def parse_role(application_name: str) -> tuple[Operation, str] | None:
    _, _, rest = application_name.partition("/")
    name, _, table = rest.partition("/")
    try:
        return Operation[name.upper()], table
    except KeyError:
        return None


class LoadClient(threading.Thread):
    def __init__(
        self,
        url: str,
        operation: Operation,
        table: str,
        statement: str,
        *,
        first_index: int,
        stop: threading.Event,
    ) -> None:
        super().__init__(name=f"probe-{operation.name.lower()}-{table}", daemon=True)
        self.operation = operation
        self.table = table
        self.samples: list[QuerySample] = []
        self._statement = statement
        self._next_index = first_index
        self._stop = stop
        # Connect in the caller's thread so a connection error surfaces before the run.
        self._connection = connect(url, role(operation, table))
        self.pid = self._connection.info.backend_pid

    def run(self) -> None:
        with self._connection as connection:
            while not self._stop.is_set():
                params: tuple[Any, ...] | None = None
                if self.operation is Operation.WRITE:
                    params = (self._next_index,)
                    self._next_index += 1
                start = time.perf_counter()
                error: str | None = None
                try:
                    connection.execute(self._statement, params)
                except Exception as exc:  # Every failure is a measured outcome.
                    error = str(exc).strip().splitlines()[0] if str(exc).strip() else repr(exc)
                    if connection.closed:
                        break
                end = time.perf_counter()
                self.samples.append(
                    QuerySample(self.operation, self.table, start, end, error, self.pid)
                )
                self._stop.wait(THINK_SECONDS)

    def cancel(self) -> None:
        """Interrupt a query that is still waiting when the run is over."""
        with suppress(Exception):  # The connection may already be closed.
            self._connection.cancel_safe()
