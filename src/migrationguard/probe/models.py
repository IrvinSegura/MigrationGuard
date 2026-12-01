"""What a probe measures and the result it reports."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from migrationguard.i18n import Text
from migrationguard.rules.base import Finding


class ProbeError(Exception):
    """The probe could not run: no Docker, bad setup SQL, data that cannot be generated."""


class Operation(StrEnum):
    """The everyday statements the load clients run against each locked table."""

    # Writes first: they are what most migration locks block, so they lead the report.
    WRITE = "INSERT"
    READ = "SELECT"

    @property
    def noun(self) -> str:
        return self.noun_text.en

    @property
    def noun_text(self) -> Text:
        if self is Operation.READ:
            return Text(en="Reads", es="Lecturas")
        return Text(en="Writes", es="Escrituras")


class Verdict(StrEnum):
    SAFE = "safe"
    UNSAFE = "unsafe"
    FAILED = "failed"  # The migration itself raised an error, so it was not applied.


@dataclass(frozen=True)
class ProbeOptions:
    rows: int = 1_000_000
    # Row counts per table, keyed by the name the user typed; they win over ``rows``.
    table_rows: Mapping[str, int] = field(default_factory=dict)
    # Connections per operation and table.
    clients: int = 2
    warmup_seconds: float = 3.0
    cooldown_seconds: float = 2.0
    # Hold a read transaction on the locked tables while the migration starts (lock queue).
    long_transaction_seconds: float = 0.0
    max_blocked_seconds: float = 1.0
    timeout_seconds: float = 600.0
    sample_interval_seconds: float = 0.05
    image: str = "postgres:17-alpine"
    seed_files: tuple[Path, ...] = ()


@dataclass(frozen=True)
class QuerySample:
    """One query of a load client; times are ``time.perf_counter()`` seconds."""

    operation: Operation
    table: str
    start: float
    end: float
    error: str | None = None
    pid: int = 0  # Backend of the client that ran it, to match the monitor's samples.

    @property
    def latency_ms(self) -> float:
        return (self.end - self.start) * 1000


@dataclass(frozen=True)
class WaitingQuery:
    """A load query that waits for a lock the migration holds or is queued for."""

    pid: int
    query_start: datetime | None
    operation: Operation
    table: str


@dataclass(frozen=True)
class MonitorSample:
    at: float
    waiting: tuple[WaitingQuery, ...] = ()
    # The migration itself waits for a lock (another session holds a conflicting one).
    migration_waiting: bool = False
    # (relation, lock mode) the migration's session holds or waits for at this instant.
    migration_locks: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class StatementRun:
    sql: str
    # Line in the migration file; None for BEGIN/COMMIT added around a transactional unit.
    line: int | None
    start: float
    end: float
    lock: str | None = None  # Strongest lock the static model expects, e.g. "SHARE on prices".
    error: str | None = None

    @property
    def seconds(self) -> float:
        return self.end - self.start


@dataclass(frozen=True)
class LatencyStats:
    count: int
    errors: int
    p50_ms: float | None
    p99_ms: float | None
    max_ms: float | None


@dataclass(frozen=True)
class OperationReport:
    operation: Operation
    tables: tuple[str, ...]
    before: LatencyStats
    during: LatencyStats
    after: LatencyStats
    # Time during which at least one query of this operation waited for the migration.
    blocked_seconds: float
    # Queries the monitor saw waiting for the migration.
    blocked_queries: int
    first_error: str | None = None


@dataclass(frozen=True)
class LoadedTable:
    name: str
    rows: int
    # Filled only because a locked table references it through a foreign key.
    referenced: bool = False
    seeded: bool = False  # Data came from --seed instead of generated rows.


@dataclass(frozen=True)
class ProbeResult:
    migration_id: str
    migration_file: str
    image: str
    server_version: str
    tables: tuple[LoadedTable, ...]
    clients: int
    warmup_seconds: float
    statements: tuple[StatementRun, ...]
    operations: tuple[OperationReport, ...]
    # Time the migration's own session spent waiting for a lock (the head of the lock queue).
    migration_lock_wait_seconds: float
    # Strongest lock mode the migration was seen holding or waiting for, per relation.
    locks_observed: Mapping[str, str]
    long_transaction_seconds: float
    max_blocked_seconds: float
    findings: tuple[Finding, ...]
    error: str | None = None
    notes: tuple[Text, ...] = ()

    @property
    def migration_seconds(self) -> float:
        if not self.statements:
            return 0.0
        return self.statements[-1].end - self.statements[0].start

    @property
    def blocked_seconds(self) -> float:
        return max((op.blocked_seconds for op in self.operations), default=0.0)

    @property
    def verdict(self) -> Verdict:
        if self.error is not None:
            return Verdict.FAILED
        if self.blocked_seconds > self.max_blocked_seconds:
            return Verdict.UNSAFE
        return Verdict.SAFE
