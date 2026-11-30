"""Run every enabled rule over every statement of every migration unit."""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from migrationguard.analysis.context import AnalysisContext
from migrationguard.catalog.models import Catalog
from migrationguard.config.models import Settings
from migrationguard.parsing.parser import SqlParseError, parse
from migrationguard.risk.scorer import assess
from migrationguard.rules.base import (
    PARSE_ERROR_RULE_ID,
    UNANALYZABLE_RULE_ID,
    Finding,
    Rule,
)
from migrationguard.rules.registry import all_rules
from migrationguard.rules.severity import Severity
from migrationguard.sources.base import MigrationUnit
from migrationguard.suppression import parse_suppressions


@dataclass
class AnalysisResult:
    findings: list[Finding] = field(default_factory=list)
    units_analyzed: int = 0
    parse_errors: int = 0
    suppressed: int = 0
    # Online mode: server_version_num of the database whose catalog was used.
    online_server_version: int | None = None


def analyze(
    units: list[MigrationUnit],
    rules: list[Rule],
    settings: Settings,
    catalog: Catalog | None = None,
) -> AnalysisResult:
    """Run ``rules`` over ``units``; with a ``catalog`` (online mode), weigh real table sizes."""
    result = AnalysisResult(
        online_server_version=catalog.server_version_num if catalog is not None else None
    )
    known_rule_ids = {cls.id for cls in all_rules()}
    enabled_rule_ids = {rule.id for rule in rules}
    for unit in units:
        result.units_analyzed += 1
        if unit.unanalyzable_reason is not None:
            result.findings.append(_unanalyzable_finding(unit, unit.unanalyzable_reason))
            continue
        try:
            statements = parse(unit.sql)
        except SqlParseError as error:
            result.parse_errors += 1
            result.findings.append(_parse_error_finding(unit, error))
            continue

        suppressions = parse_suppressions(unit, statements, known_rule_ids)
        result.findings.extend(suppressions.problems)
        ctx = AnalysisContext(
            pg_version=settings.pg_version,
            unit=unit,
            in_transaction=unit.transactional,
            catalog=catalog,
        )
        for stmt in statements:
            for rule in rules:
                for finding in rule.check(stmt, ctx):
                    if suppressions.consume(stmt, finding.rule_id):
                        result.suppressed += 1
                    else:
                        located = in_source(finding, unit, stmt.offset)
                        if catalog is not None:
                            located = assess(located, catalog, settings.online)
                        # An explicit severity in the config wins over the size adjustment.
                        result.findings.append(_with_configured_severity(located, settings))
            ctx.apply(stmt)  # Rules must see the state *before* the statement runs.
        result.findings.extend(suppressions.unused(unit, enabled_rule_ids))
    return result


def in_source(finding: Finding, unit: MigrationUnit, offset: int) -> Finding:
    """Point a finding on generated SQL at the source line that produced it, when known."""
    lines = unit.source_lines(offset)
    if not lines:
        return finding
    return replace(finding, line=lines[0], column=unit.source_column(lines[0]), generated=False)


def _with_configured_severity(finding: Finding, settings: Settings) -> Finding:
    override = settings.severity_override(finding.rule_id)
    return finding if override is None else replace(finding, severity=override)


def _parse_error_finding(unit: MigrationUnit, error: SqlParseError) -> Finding:
    return Finding(
        rule_id=PARSE_ERROR_RULE_ID,
        rule_name="parse-error",
        severity=Severity.ERROR,
        message=f"PostgreSQL could not parse this migration: {error.message}.",
        suggestion="Fix the syntax error; no other rule ran on this file.",
        message_es=f"PostgreSQL no pudo parsear esta migración: {error.message}.",
        suggestion_es="Corrige el error de sintaxis; ninguna otra regla corrió sobre este archivo.",
        file=str(unit.source_file),
        line=error.line,
        column=error.column,
        sql="",
        generated=unit.generated,
    )


def _unanalyzable_finding(unit: MigrationUnit, reason: str) -> Finding:
    return Finding(
        rule_id=UNANALYZABLE_RULE_ID,
        rule_name="unanalyzable-migration",
        severity=Severity.WARNING,
        message=(
            f"The SQL of migration {unit.id} could not be generated offline, so it was not "
            f"analyzed ({reason}). This usually means its code reads data from the database."
        ),
        suggestion=(
            "Review it by hand, or move the data-dependent logic into op.execute() with "
            "plain SQL so it can be analyzed."
        ),
        message_es=(
            f"El SQL de la migración {unit.id} no se pudo generar offline, así que no se "
            f"analizó ({reason}). Normalmente significa que su código lee datos de la base."
        ),
        suggestion_es=(
            "Revísala a mano, o mueve la lógica que depende de los datos a op.execute() con "
            "SQL plano para que se pueda analizar."
        ),
        file=str(unit.source_file),
        line=1,
        column=1,
        sql="",
        # Line 1 of the revision file itself: there is no generated SQL to point into.
        generated=False,
    )
