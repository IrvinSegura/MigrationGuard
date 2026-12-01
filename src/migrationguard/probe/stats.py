"""Turn the raw query and monitor samples into latencies and blocked time."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence

from migrationguard.probe.models import (
    LatencyStats,
    MonitorSample,
    Operation,
    OperationReport,
    QuerySample,
)


def percentile(values: Sequence[float], fraction: float) -> float | None:
    """Nearest-rank percentile: the smallest value with ``fraction`` of the data at or below."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(math.ceil(fraction * len(ordered)), 1)
    return ordered[rank - 1]


def latency_stats(samples: Iterable[QuerySample]) -> LatencyStats:
    samples = list(samples)
    latencies = [s.latency_ms for s in samples if s.error is None]
    return LatencyStats(
        count=len(samples),
        errors=sum(1 for s in samples if s.error is not None),
        p50_ms=percentile(latencies, 0.50),
        p99_ms=percentile(latencies, 0.99),
        max_ms=max(latencies, default=None),
    )


def split_phases(
    samples: Iterable[QuerySample], start: float, end: float
) -> tuple[list[QuerySample], list[QuerySample], list[QuerySample]]:
    """Queries that ended before the migration, overlapped it, or started after it.

    A query that started just before the migration and waited for it counts as "during":
    overlap, not the start time, is what decides whether the migration could affect it.
    """
    before: list[QuerySample] = []
    during: list[QuerySample] = []
    after: list[QuerySample] = []
    for sample in samples:
        if sample.end <= start:
            before.append(sample)
        elif sample.start >= end:
            after.append(sample)
        else:
            during.append(sample)
    return before, during, after


def _clipped_spans(
    samples: Sequence[MonitorSample], window: tuple[float, float], interval: float
) -> Iterable[tuple[MonitorSample, float]]:
    """Each sample with the time it stands for (until the next one), inside ``window``."""
    ordered = sorted(samples, key=lambda s: s.at)
    for index, sample in enumerate(ordered):
        until = ordered[index + 1].at if index + 1 < len(ordered) else sample.at + interval
        span = min(until, window[1]) - max(sample.at, window[0])
        if span > 0:
            yield sample, span


def migration_wait_seconds(
    samples: Sequence[MonitorSample], window: tuple[float, float], interval: float
) -> float:
    """Time the migration's own session waited for a lock, as sampled by the monitor."""
    return sum(
        span
        for sample, span in _clipped_spans(samples, window, interval)
        if sample.migration_waiting
    )


def blocked_samples(
    queries: Iterable[QuerySample], monitor: Iterable[MonitorSample], operation: Operation
) -> list[QuerySample]:
    """The load queries the monitor saw waiting for the migration at least once.

    A sample says *that* a backend waited; the client's own timing of the query says for
    how long, so the result does not depend on the sampling interval.
    """
    by_pid: dict[int, list[QuerySample]] = {}
    for query in queries:
        if query.operation is operation:
            by_pid.setdefault(query.pid, []).append(query)
    matched: dict[tuple[int, float], QuerySample] = {}
    for sample in monitor:
        for waiting in sample.waiting:
            if waiting.operation is not operation:
                continue
            for query in by_pid.get(waiting.pid, ()):
                if query.start <= sample.at <= query.end:
                    matched[(query.pid, query.start)] = query
                    break
    return sorted(matched.values(), key=lambda q: q.start)


def union_seconds(intervals: Iterable[tuple[float, float]]) -> float:
    """Length of the union of ``(start, end)`` intervals."""
    total = 0.0
    current: tuple[float, float] | None = None
    for start, end in sorted(intervals):
        if current is None or start > current[1]:
            if current is not None:
                total += current[1] - current[0]
            current = (start, end)
        else:
            current = (current[0], max(current[1], end))
    if current is not None:
        total += current[1] - current[0]
    return total


def blocked_seconds(blocked: Iterable[QuerySample], migration_start: float) -> float:
    """Time during which at least one of the ``blocked`` queries was waiting.

    A query cannot wait for the migration before it starts, so time before is not counted.
    """
    return union_seconds(
        (max(q.start, migration_start), q.end) for q in blocked if q.end > migration_start
    )


# Strength order of the lock modes as pg_locks names them.
_MODES = (
    "AccessShareLock",
    "RowShareLock",
    "RowExclusiveLock",
    "ShareUpdateExclusiveLock",
    "ShareLock",
    "ShareRowExclusiveLock",
    "ExclusiveLock",
    "AccessExclusiveLock",
)


def lock_label(mode: str) -> str:
    """``ShareRowExclusiveLock`` -> ``SHARE ROW EXCLUSIVE``, the spelling of the docs."""
    words: list[str] = []
    for char in mode.removesuffix("Lock"):
        if char.isupper() and words:
            words.append(" ")
        words.append(char.upper())
    return "".join(words)


def strongest_locks(samples: Iterable[MonitorSample], tables: Iterable[str]) -> dict[str, str]:
    """Strongest mode the migration held or requested on each of ``tables`` (``SHARE``...).

    A requested lock counts: after a long wait, the lock may be held for a millisecond only,
    shorter than the sampling interval.
    """
    wanted = set(tables)
    strongest: dict[str, int] = {}
    for sample in samples:
        for relation, mode in sample.migration_locks:
            if relation in wanted and mode in _MODES:
                strongest[relation] = max(strongest.get(relation, -1), _MODES.index(mode))
    return {relation: lock_label(_MODES[rank]) for relation, rank in strongest.items()}


def operation_report(
    operation: Operation,
    tables: Sequence[str],
    *,
    queries: Iterable[QuerySample],
    monitor: Sequence[MonitorSample],
    window: tuple[float, float],
) -> OperationReport:
    own = [q for q in queries if q.operation is operation]
    before, during, after = split_phases(own, *window)
    first_error = next((q.error for q in own if q.error is not None), None)
    blocked = blocked_samples(own, monitor, operation)
    return OperationReport(
        operation=operation,
        tables=tuple(tables),
        before=latency_stats(before),
        during=latency_stats(during),
        after=latency_stats(after),
        blocked_seconds=blocked_seconds(blocked, window[0]),
        blocked_queries=len(blocked),
        first_error=first_error,
    )
