"""Inline suppressions: ``-- migrationguard:ignore MG001 reason="..."``.

A suppression comment on its own line covers the next statement; a comment after code on
the same line covers that statement. A reason is mandatory so every exception is auditable;
suppressions without one are reported and not applied.

Comments are read from the SQL and, for Alembic, from the revision's Python source
(``# migrationguard:ignore ...``). A Python comment covers the next Python statement (or,
after code, the innermost statement on its line), and with it every SQL statement that
statement generated.
"""

from __future__ import annotations

import ast
import io
import re
import tokenize
from bisect import bisect_left, bisect_right
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field

from pglast.parser import scan

from migrationguard.i18n import Text
from migrationguard.parsing.locations import LineIndex
from migrationguard.parsing.statement import Statement
from migrationguard.rules.base import (
    INVALID_SUPPRESSION_RULE_ID,
    UNUSED_SUPPRESSION_RULE_ID,
    Finding,
)
from migrationguard.rules.severity import Severity
from migrationguard.sources.base import MigrationUnit

_COMMENT_TOKENS = {"SQL_COMMENT", "C_COMMENT"}
_DIRECTIVE = re.compile(r"migrationguard:ignore\b(?P<rest>.*)", re.IGNORECASE | re.DOTALL)
_RULE_IDS = re.compile(r"^\s*(?P<ids>[A-Za-z]{2}\d{3}(?:\s*,\s*[A-Za-z]{2}\d{3})*)")
_REASON = re.compile(r'\breason\s*=\s*"(?P<reason>[^"]*)"', re.IGNORECASE)


@dataclass
class Suppression:
    rule_ids: frozenset[str]
    reason: str
    line: int
    column: int
    comment: str
    # Offsets of the SQL statements it covers: one for a SQL comment, any number for Python.
    statement_offsets: frozenset[int]
    generated: bool = False
    used: set[str] = field(default_factory=set)


@dataclass
class SuppressionSet:
    suppressions: list[Suppression] = field(default_factory=list)
    problems: list[Finding] = field(default_factory=list)

    def consume(self, stmt: Statement, rule_id: str) -> bool:
        """True (and mark the suppression used) when ``rule_id`` is suppressed on ``stmt``."""
        for suppression in self.suppressions:
            if stmt.offset in suppression.statement_offsets and rule_id in suppression.rule_ids:
                suppression.used.add(rule_id)
                return True
        return False

    def unused(self, unit: MigrationUnit, enabled_rule_ids: Collection[str]) -> list[Finding]:
        """Report suppressions of enabled rules that matched nothing (stale or misplaced)."""
        findings: list[Finding] = []
        for suppression in self.suppressions:
            stale = sorted(
                rule_id
                for rule_id in suppression.rule_ids - suppression.used
                if rule_id in enabled_rule_ids
            )
            if stale:
                findings.append(
                    _meta_finding(
                        unit,
                        _Comment(
                            suppression.comment,
                            suppression.line,
                            suppression.column,
                            suppression.generated,
                        ),
                        rule_id=UNUSED_SUPPRESSION_RULE_ID,
                        name="unused-suppression",
                        severity=Severity.INFO,
                        message=Text(
                            en=(
                                f"Suppression of {', '.join(stale)} matched no finding on the "
                                "statement it covers."
                            ),
                            es=(
                                f"La supresión de {', '.join(stale)} no coincidió con ningún "
                                "hallazgo de la sentencia que cubre."
                            ),
                        ),
                        suggestion=Text(
                            en="Remove the comment, or move it right above the statement.",
                            es="Quita el comentario o muévelo justo arriba de la sentencia.",
                        ),
                    )
                )
        return findings


@dataclass(frozen=True)
class _Comment:
    text: str
    line: int
    column: int
    # The position is in generated SQL, not in the unit's file.
    generated: bool


def _meta_finding(
    unit: MigrationUnit,
    comment: _Comment,
    *,
    rule_id: str = INVALID_SUPPRESSION_RULE_ID,
    name: str = "invalid-suppression",
    severity: Severity = Severity.WARNING,
    message: Text,
    suggestion: Text,
) -> Finding:
    return Finding(
        rule_id=rule_id,
        rule_name=name,
        severity=severity,
        message=message.en,
        suggestion=suggestion.en,
        message_es=message.es,
        suggestion_es=suggestion.es,
        file=str(unit.source_file),
        line=comment.line,
        column=comment.column,
        sql=comment.text,
        generated=comment.generated,
    )


def _problem(unit: MigrationUnit, comment: _Comment, message: Text, suggestion: Text) -> Finding:
    return _meta_finding(unit, comment, message=message, suggestion=suggestion)


def _parse_directive(
    unit: MigrationUnit,
    comment: _Comment,
    rest: str,
    known_rule_ids: Collection[str],
    targets: frozenset[int] | None,
) -> tuple[Suppression | None, list[Finding]]:
    ids_match = _RULE_IDS.match(rest)
    if ids_match is None:
        return None, [
            _problem(
                unit,
                comment,
                Text(
                    en="Suppression comment names no rule id.",
                    es="El comentario de supresión no nombra ningún id de regla.",
                ),
                Text(
                    en='Write it as: migrationguard:ignore MG001 reason="why it is safe"',
                    es='Escríbelo así: migrationguard:ignore MG001 reason="por qué es seguro"',
                ),
            )
        ]
    reason_match = _REASON.search(rest)
    reason = reason_match.group("reason").strip() if reason_match else ""
    if not reason:
        return None, [
            _problem(
                unit,
                comment,
                Text(
                    en="Suppression has no reason, so it was not applied.",
                    es="La supresión no tiene motivo, así que no se aplicó.",
                ),
                Text(
                    en='Add reason="..." explaining why the statement is safe here.',
                    es='Agrega reason="..." explicando por qué la sentencia es segura aquí.',
                ),
            )
        ]

    problems: list[Finding] = []
    rule_ids = {part.strip().upper() for part in ids_match.group("ids").split(",")}
    unknown = sorted(rule_ids - set(known_rule_ids))
    if unknown:
        problems.append(
            _problem(
                unit,
                comment,
                Text(
                    en=f"Suppression names unknown rule id {', '.join(unknown)}.",
                    es=f"La supresión nombra un id de regla desconocido: {', '.join(unknown)}.",
                ),
                Text(
                    en="Check the id with the rule list in the README.",
                    es="Revisa el id con la lista de reglas del README.",
                ),
            )
        )
    rule_ids -= set(unknown)
    if not rule_ids:
        return None, problems
    if targets is None:
        problems.append(
            _problem(
                unit,
                comment,
                Text(
                    en="Suppression comment is not followed by any statement.",
                    es="El comentario de supresión no tiene ninguna sentencia después.",
                ),
                Text(
                    en="Place it right above the statement it should cover.",
                    es="Ponlo justo arriba de la sentencia que debe cubrir.",
                ),
            )
        )
        return None, problems
    suppression = Suppression(
        rule_ids=frozenset(rule_ids),
        reason=reason,
        line=comment.line,
        column=comment.column,
        comment=comment.text,
        statement_offsets=targets,
        generated=comment.generated,
    )
    return suppression, problems


def parse_suppressions(
    unit: MigrationUnit, statements: list[Statement], known_rule_ids: Collection[str]
) -> SuppressionSet:
    result = SuppressionSet()
    for comment, rest, targets in [
        *_sql_directives(unit, statements),
        *_python_directives(unit, statements),
    ]:
        suppression, problems = _parse_directive(unit, comment, rest, known_rule_ids, targets)
        result.problems.extend(problems)
        if suppression is not None:
            result.suppressions.append(suppression)
    return result


_Directive = tuple[_Comment, str, frozenset[int] | None]


def _sql_directives(unit: MigrationUnit, statements: list[Statement]) -> Iterator[_Directive]:
    sql = unit.sql
    index = LineIndex(sql)
    starts = sorted(stmt.offset for stmt in statements)
    for token in scan(sql):
        if token.name not in _COMMENT_TOKENS:
            continue
        raw = sql[token.start : token.end + 1]
        directive = _DIRECTIVE.search(raw)
        if directive is None:
            continue
        text = raw.removesuffix("*/").strip()
        position = index.position(token.start)
        source_lines = unit.source_lines(token.start)
        if source_lines:  # A comment inside op.execute(): report it at that call.
            line = source_lines[0]
            comment = _Comment(text, line, unit.source_column(line), generated=False)
        else:
            comment = _Comment(text, position.line, position.column, generated=unit.generated)
        target = _target_offset(sql, token.start, starts, index)
        yield comment, directive.group("rest"), None if target is None else frozenset({target})


def _target_offset(sql: str, comment_start: int, starts: list[int], index: LineIndex) -> int | None:
    """Offset of the statement a SQL comment covers, or None when there is none."""
    line_start = comment_start - (index.position(comment_start).column - 1)
    if sql[line_start:comment_start].strip():
        # Code before the comment on the same line: it belongs to that statement.
        position = bisect_right(starts, comment_start) - 1
        return starts[position] if position >= 0 else None
    position = bisect_left(starts, comment_start)
    return starts[position] if position < len(starts) else None


def _python_directives(unit: MigrationUnit, statements: list[Statement]) -> Iterator[_Directive]:
    source = unit.python_source
    if source is None or "migrationguard:ignore" not in source.lower():
        return
    try:
        tree = ast.parse(source)
        tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    except (SyntaxError, tokenize.TokenError):
        return  # Alembic imported it, so this only happens if the file changed meanwhile.
    spans = [
        (node.lineno, node.end_lineno or node.lineno)
        for node in ast.walk(tree)
        if isinstance(node, ast.stmt)
    ]
    for token in tokens:
        if token.type != tokenize.COMMENT:
            continue
        directive = _DIRECTIVE.search(token.string)
        if directive is None:
            continue
        line, column = token.start
        trailing = bool(token.line[:column].strip())
        span = _python_span(spans, line, trailing=trailing)
        targets = (
            None
            if span is None
            else frozenset(
                stmt.offset
                for stmt in statements
                if any(span[0] <= lineno <= span[1] for lineno in unit.source_lines(stmt.offset))
            )
        )
        comment = _Comment(token.string.strip(), line, column + 1, generated=False)
        yield comment, directive.group("rest"), targets


def _python_span(
    spans: list[tuple[int, int]], line: int, *, trailing: bool
) -> tuple[int, int] | None:
    """Lines of the Python statement a comment on ``line`` covers."""
    if trailing:
        # The innermost statement that contains the comment's line.
        containing = [span for span in spans if span[0] <= line <= span[1]]
        return min(containing, key=lambda span: span[1] - span[0], default=None)
    # The next statement, as a whole: a ``with`` block covers everything inside it.
    following = [span for span in spans if span[0] > line]
    if not following:
        return None
    first = min(start for start, _ in following)
    return max((span for span in following if span[0] == first), key=lambda span: span[1])
