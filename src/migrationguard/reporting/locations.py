"""Where a finding points to, in the form CI systems expect."""

from __future__ import annotations

from pathlib import PurePath

from migrationguard.reporting.risk_text import describe_risk
from migrationguard.rules.base import Finding


def posix_path(file: str) -> str:
    """Forward slashes, relative as reported: what GitHub and SARIF viewers resolve."""
    return PurePath(file).as_posix()


def file_position(finding: Finding) -> tuple[int, int]:
    """Line and column in the file itself.

    A finding on generated SQL (a statement Alembic wrote on its own) has no line in the
    file, so it is attached to the top of the file and its message says where it is.
    """
    return (1, 1) if finding.generated else (finding.line, finding.column)


def full_message(finding: Finding) -> str:
    where = f" (line {finding.line} of the generated SQL)" if finding.generated else ""
    size = describe_risk(finding)
    sized = f" {size}" if size else ""
    return f"{finding.message}{where}{sized} Fix: {finding.suggestion}"
