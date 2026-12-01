"""Every rule id a report can contain: the built-in rules plus the analysis meta findings."""

from __future__ import annotations

from dataclasses import dataclass

from migrationguard.rules.base import (
    INVALID_SUPPRESSION_RULE_ID,
    PARSE_ERROR_RULE_ID,
    UNANALYZABLE_RULE_ID,
    UNUSED_SUPPRESSION_RULE_ID,
)
from migrationguard.rules.registry import all_rules
from migrationguard.rules.severity import Severity


@dataclass(frozen=True)
class RuleInfo:
    id: str
    name: str
    severity: Severity
    summary: str


_META_RULES = (
    RuleInfo(
        PARSE_ERROR_RULE_ID,
        "parse-error",
        Severity.ERROR,
        "PostgreSQL cannot parse the migration; no rule ran on it",
    ),
    RuleInfo(
        UNANALYZABLE_RULE_ID,
        "unanalyzable-migration",
        Severity.WARNING,
        "The SQL of an Alembic revision could not be generated offline",
    ),
    RuleInfo(
        UNUSED_SUPPRESSION_RULE_ID,
        "unused-suppression",
        Severity.INFO,
        "A suppression matched no finding on its statement",
    ),
    RuleInfo(
        INVALID_SUPPRESSION_RULE_ID,
        "invalid-suppression",
        Severity.WARNING,
        "A suppression has no reason, an unknown id or no statement after it",
    ),
)


def rule_catalog() -> list[RuleInfo]:
    rules = [RuleInfo(cls.id, cls.name, cls.default_severity, cls.summary) for cls in all_rules()]
    return sorted([*rules, *_META_RULES], key=lambda info: info.id)
