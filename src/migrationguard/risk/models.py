"""How long an operation keeps its lock, and the risk measured in online mode."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from migrationguard.rules.severity import Severity


class Operation(StrEnum):
    """What the statement does with the rows while it holds the lock."""

    METADATA = "metadata"  # Catalog change only: instant once the lock is granted.
    SCAN = "scan"  # Reads every row (validation of NOT NULL, CHECK, FOREIGN KEY).
    INDEX_BUILD = "index-build"  # Reads every row and writes a new index.
    REWRITE = "rewrite"  # Writes a new copy of the table and of all its indexes.


@dataclass(frozen=True)
class Risk:
    """Risk of a finding on a table whose real size was read from the database."""

    table: str
    rows: int
    total_bytes: int
    operation: Operation
    # lock weight x duration weight x size factor; comparable between findings.
    score: float
    # Rough time the lock is held: size / configured throughput x passes over the data.
    estimated_seconds: float
    # The rule's severity, and the one the table size gives (equal when nothing changed). An
    # explicit severity in the config can still override both.
    original_severity: Severity
    sized_severity: Severity
