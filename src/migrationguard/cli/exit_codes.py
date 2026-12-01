"""Process exit codes, documented in the README."""

from __future__ import annotations

from enum import IntEnum

from migrationguard.analysis.engine import AnalysisResult
from migrationguard.rules.severity import Severity


class ExitCode(IntEnum):
    OK = 0
    FINDINGS = 1
    USAGE_ERROR = 2
    PARSE_ERROR = 3


def exit_code_for(result: AnalysisResult, fail_on: Severity) -> ExitCode:
    if result.parse_errors:
        return ExitCode.PARSE_ERROR
    if any(f.severity.rank >= fail_on.rank for f in result.findings):
        return ExitCode.FINDINGS
    return ExitCode.OK
