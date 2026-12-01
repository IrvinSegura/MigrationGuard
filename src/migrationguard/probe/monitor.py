"""Sample ``pg_stat_activity`` and ``pg_locks`` while the migration runs."""

from __future__ import annotations

import threading
import time

from migrationguard.probe.container import APPLICATION_PREFIX, connect
from migrationguard.probe.load import parse_role
from migrationguard.probe.models import MonitorSample, WaitingQuery

# A load query counts as blocked by the migration when the migration's backend is among its
# blockers: holding a conflicting lock, or queued ahead of it for one (the lock queue).
WAITING_SQL = f"""
SELECT pid, query_start, application_name
FROM pg_stat_activity
WHERE wait_event_type = 'Lock'
  AND application_name LIKE '{APPLICATION_PREFIX}/%%'
  AND %(migration)s = ANY(pg_blocking_pids(pid))
"""

MIGRATION_LOCKS_SQL = """
SELECT CASE WHEN locktype = 'relation' THEN relation::regclass::text END, mode, granted
FROM pg_locks
WHERE pid = %(migration)s
"""


class LockMonitor(threading.Thread):
    def __init__(self, url: str, migration_pid: int, interval: float) -> None:
        super().__init__(name="probe-monitor", daemon=True)
        self.samples: list[MonitorSample] = []
        self.error: str | None = None
        self._connection = connect(url, "monitor")
        self._params = {"migration": migration_pid}
        self._interval = interval
        self._stop = threading.Event()

    def run(self) -> None:
        with self._connection as connection:
            while not self._stop.is_set():
                started = time.perf_counter()
                try:
                    waiting_rows = connection.execute(WAITING_SQL, self._params).fetchall()
                    lock_rows = connection.execute(MIGRATION_LOCKS_SQL, self._params).fetchall()
                except Exception as exc:  # Reported; the run goes on without samples.
                    self.error = str(exc).strip()
                    break
                waiting = []
                for pid, query_start, application_name in waiting_rows:
                    parsed = parse_role(str(application_name))
                    if parsed is not None:
                        waiting.append(WaitingQuery(int(pid), query_start, *parsed))
                self.samples.append(
                    MonitorSample(
                        at=started,
                        waiting=tuple(waiting),
                        migration_waiting=any(not granted for _, _, granted in lock_rows),
                        migration_locks=tuple(
                            (str(relation), str(mode))
                            for relation, mode, _ in lock_rows
                            if relation is not None
                        ),
                    )
                )
                elapsed = time.perf_counter() - started
                self._stop.wait(max(self._interval - elapsed, 0))

    def stop(self) -> None:
        self._stop.set()
