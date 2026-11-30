"""Adjust a finding's severity to the real size of the table it touches (online mode).

``risk = lock_weight(level) x duration_weight(operation) x size_factor(bytes)``

The score ranks findings; the severity itself follows two configurable row thresholds,
because "how many rows" is what a team can reason about and agree on:

- below ``small_table_rows`` the lock lasts milliseconds, so the finding becomes ``info``;
- from ``large_table_rows`` on, it becomes ``error`` whatever the rule's default;
- in between, the rule's own severity stays.

Findings whose danger does not grow with size (a lock queue, a rename that breaks the
running code, a drop) have no operation and are left alone.
"""

from __future__ import annotations

import math
from dataclasses import replace

from migrationguard.analysis.locks import LockLevel
from migrationguard.catalog.models import Catalog, RelationStats
from migrationguard.config.models import OnlineSettings
from migrationguard.risk.models import Operation, Risk
from migrationguard.rules.base import Finding
from migrationguard.rules.severity import Severity

LOCK_WEIGHTS = {
    LockLevel.ACCESS_SHARE: 0,
    LockLevel.ROW_SHARE: 0,
    LockLevel.ROW_EXCLUSIVE: 1,
    LockLevel.SHARE_UPDATE_EXCLUSIVE: 1,
    LockLevel.SHARE: 6,
    LockLevel.SHARE_ROW_EXCLUSIVE: 7,
    LockLevel.EXCLUSIVE: 8,
    LockLevel.ACCESS_EXCLUSIVE: 10,
}
DURATION_WEIGHTS = {
    Operation.METADATA: 1,
    Operation.SCAN: 5,
    Operation.INDEX_BUILD: 8,
    Operation.REWRITE: 10,
}
# Passes over the table's bytes, for the time estimate: a rewrite reads and writes everything.
_PASSES = {
    Operation.METADATA: 0.0,
    Operation.SCAN: 1.0,
    Operation.INDEX_BUILD: 1.5,
    Operation.REWRITE: 2.0,
}
_MIB = 1024 * 1024


def size_factor(total_bytes: int) -> float:
    """0 for an empty table, 1 at about 9 MiB, 3 at 1 GiB, 4 at 10 GiB."""
    return math.log10(1 + total_bytes / _MIB)


def risk_score(lock: LockLevel, operation: Operation, total_bytes: int) -> float:
    return LOCK_WEIGHTS[lock] * DURATION_WEIGHTS[operation] * size_factor(total_bytes)


def estimated_seconds(operation: Operation, total_bytes: int, throughput_mb_s: float) -> float:
    return total_bytes * _PASSES[operation] / (throughput_mb_s * 1_000_000)


def _largest(catalog: Catalog, tables: tuple[str, ...]) -> RelationStats | None:
    known = [stats for table in tables if (stats := catalog.relation(table)) is not None]
    return max(known, key=lambda stats: (stats.total_bytes, stats.rows), default=None)


def sized_severity(rows: int, default: Severity, settings: OnlineSettings) -> Severity:
    if rows < settings.small_table_rows:
        return Severity.INFO
    if rows >= settings.large_table_rows:
        return Severity.ERROR
    return default


def assess(finding: Finding, catalog: Catalog, settings: OnlineSettings) -> Finding:
    """The finding with its measured risk and size-adjusted severity, when it applies."""
    if finding.operation is None or finding.lock is None:
        return finding
    stats = _largest(catalog, finding.tables)
    if stats is None:
        return finding  # Not in the database yet (an earlier migration was not applied).
    severity = sized_severity(stats.rows, finding.severity, settings)
    risk = Risk(
        table=stats.qualified_name,
        rows=stats.rows,
        total_bytes=stats.total_bytes,
        operation=finding.operation,
        score=round(risk_score(finding.lock, finding.operation, stats.total_bytes), 1),
        estimated_seconds=estimated_seconds(
            finding.operation, stats.total_bytes, settings.rewrite_throughput_mb_s
        ),
        original_severity=finding.severity,
        sized_severity=severity,
    )
    return replace(finding, severity=severity, risk=risk)
