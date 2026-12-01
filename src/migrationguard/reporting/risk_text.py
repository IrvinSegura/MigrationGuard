"""One sentence about the real table size behind a finding (online mode)."""

from __future__ import annotations

from migrationguard.analysis.locks import LockLevel, blocks
from migrationguard.risk.models import Risk
from migrationguard.rules.base import Finding

_ROW_UNITS = ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "k"))
# Same units as pg_size_pretty(): powers of 1024 named kB, MB...
_BYTE_UNITS = ((1024**4, "TB"), (1024**3, "GB"), (1024**2, "MB"), (1024, "kB"))


def human_rows(rows: int) -> str:
    for size, unit in _ROW_UNITS:
        if rows >= size:
            return f"{rows / size:.1f}{unit} rows"
    return f"{rows} row" if rows == 1 else f"{rows} rows"


def human_bytes(total: int) -> str:
    for size, unit in _BYTE_UNITS:
        if total >= size:
            return f"{total / size:.1f} {unit}"
    return f"{total} bytes"


def human_duration(seconds: float) -> str:
    if seconds < 1:
        return "under a second"
    if seconds < 90:
        return f"about {round(seconds)} s"
    if seconds < 90 * 60:
        return f"about {round(seconds / 60)} min"
    return f"about {seconds / 3600:.1f} h"


def _blocked(lock: LockLevel | None) -> str:
    blocked = blocks(lock) if lock is not None else []
    if "SELECT" in blocked:
        return "reads and writes"
    if blocked:
        return "writes"
    return "schema changes"


def _adjustment(risk: Risk) -> str:
    if risk.sized_severity == risk.original_severity:
        return ""
    direction = "raised" if risk.sized_severity.rank > risk.original_severity.rank else "lowered"
    return f"; severity {direction} from {risk.original_severity.value} by size"


def describe_risk(finding: Finding) -> str | None:
    risk = finding.risk
    if risk is None:
        return None
    return (
        f"{risk.table}: {human_rows(risk.rows)} / {human_bytes(risk.total_bytes)} (online), "
        f"{human_duration(risk.estimated_seconds)} of blocked {_blocked(finding.lock)}"
        f"{_adjustment(risk)}."
    )
