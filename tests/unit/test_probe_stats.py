from __future__ import annotations

import pytest

from migrationguard.probe.models import MonitorSample, Operation, QuerySample, WaitingQuery
from migrationguard.probe.stats import (
    blocked_samples,
    blocked_seconds,
    latency_stats,
    lock_label,
    migration_wait_seconds,
    operation_report,
    percentile,
    split_phases,
    strongest_locks,
    union_seconds,
)

WRITE, READ = Operation.WRITE, Operation.READ


def _query(start: float, end: float, *, pid: int = 1, op: Operation = WRITE) -> QuerySample:
    return QuerySample(op, "prices", start, end, pid=pid)


def _waiting(at: float, *pids: int, op: Operation = WRITE) -> MonitorSample:
    return MonitorSample(at=at, waiting=tuple(WaitingQuery(p, None, op, "prices") for p in pids))


@pytest.mark.parametrize(
    ("fraction", "expected"), [(0.5, 50.0), (0.99, 99.0), (1.0, 100.0), (0.001, 1.0)]
)
def test_nearest_rank_percentile(fraction: float, expected: float) -> None:
    values = [float(v) for v in range(100, 0, -1)]

    assert percentile(values, fraction) == expected


def test_percentile_of_nothing_is_none() -> None:
    assert percentile([], 0.99) is None


def test_latency_stats_ignore_failed_queries_for_latency() -> None:
    samples = [
        _query(0, 0.002),
        _query(0, 0.004),
        QuerySample(WRITE, "prices", 0, 9.0, error="lock timeout"),
    ]

    stats = latency_stats(samples)

    assert stats.count == 3
    assert stats.errors == 1
    assert stats.max_ms == pytest.approx(4.0)


def test_phases_use_overlap_with_the_migration() -> None:
    before, during, after = split_phases(
        [
            _query(0.0, 0.9),  # Ended before the migration started.
            _query(0.9, 3.0),  # Started before, waited for it: during.
            _query(1.5, 1.6),  # Inside.
            _query(2.5, 2.6),  # Started after it ended.
        ],
        start=1.0,
        end=2.0,
    )

    assert [q.start for q in before] == [0.0]
    assert [q.start for q in during] == [0.9, 1.5]
    assert [q.start for q in after] == [2.5]


def test_union_merges_overlapping_intervals() -> None:
    assert union_seconds([(0, 2), (1, 3), (5, 6), (5.5, 5.7)]) == pytest.approx(4.0)
    assert union_seconds([]) == 0


def test_blocked_time_comes_from_the_query_timing_not_the_sampling() -> None:
    queries = [
        _query(0.5, 4.0, pid=1),  # Waited; started before the migration at 1.0.
        _query(1.0, 3.5, pid=2),  # Waited, overlapping the first one.
        _query(4.1, 4.2, pid=1),  # Never seen waiting.
        _query(1.0, 2.0, pid=3, op=READ),
    ]
    monitor = [_waiting(1.2, 1, 2), _waiting(3.0, 1), _waiting(1.5, 3, op=READ)]

    blocked = blocked_samples(queries, monitor, WRITE)

    assert [(q.pid, q.start) for q in blocked] == [(1, 0.5), (2, 1.0)]
    # From the migration start (1.0) to the end of the longest wait (4.0).
    assert blocked_seconds(blocked, migration_start=1.0) == pytest.approx(3.0)


def test_operation_report_counts_blocked_queries() -> None:
    queries = [_query(0.0, 0.5), _query(1.0, 2.0, pid=2), _query(2.5, 2.6)]

    report = operation_report(
        WRITE, ["prices"], queries=queries, monitor=[_waiting(1.5, 2)], window=(1.0, 2.0)
    )

    assert report.blocked_queries == 1
    assert report.blocked_seconds == pytest.approx(1.0)
    assert (report.before.count, report.during.count, report.after.count) == (1, 1, 1)


def test_migration_wait_is_clipped_to_the_migration() -> None:
    samples = [
        MonitorSample(at=0.0, migration_waiting=True),
        MonitorSample(at=1.0, migration_waiting=True),
        MonitorSample(at=2.0, migration_waiting=False),
        MonitorSample(at=3.0, migration_waiting=True),
    ]

    assert migration_wait_seconds(samples, (0.5, 2.5), interval=0.05) == pytest.approx(1.5)


def test_lock_labels_use_the_spelling_of_the_docs() -> None:
    assert lock_label("ShareRowExclusiveLock") == "SHARE ROW EXCLUSIVE"
    assert lock_label("AccessExclusiveLock") == "ACCESS EXCLUSIVE"


def test_strongest_lock_per_table() -> None:
    samples = [
        MonitorSample(at=0, migration_locks=(("prices", "ShareUpdateExclusiveLock"),)),
        MonitorSample(
            at=1,
            migration_locks=(("prices", "AccessExclusiveLock"), ("pg_class", "AccessShareLock")),
        ),
    ]

    assert strongest_locks(samples, ["prices"]) == {"prices": "ACCESS EXCLUSIVE"}
