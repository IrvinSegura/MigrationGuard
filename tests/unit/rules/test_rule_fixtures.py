"""Every rule must fire on its bad-*.sql fixtures and stay silent on its good-*.sql ones."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import FIXTURES, analyze_sql
from migrationguard.rules.base import Rule
from migrationguard.rules.registry import all_rules

RULE_FIXTURES = FIXTURES / "rules"


def _fixture_cases() -> list[tuple[str, Path]]:
    return [
        (rule_dir.name, sql_file)
        for rule_dir in sorted(RULE_FIXTURES.iterdir())
        for sql_file in sorted(rule_dir.glob("*.sql"))
    ]


@pytest.mark.parametrize("rule_cls", all_rules(), ids=lambda cls: cls.id)
def test_every_rule_has_good_and_bad_fixtures(rule_cls: type[Rule]) -> None:
    rule_dir = RULE_FIXTURES / rule_cls.id
    assert list(rule_dir.glob("bad-*.sql")), f"{rule_cls.id} has no bad-*.sql fixture"
    assert list(rule_dir.glob("good-*.sql")), f"{rule_cls.id} has no good-*.sql fixture"


@pytest.mark.parametrize(
    ("rule_id", "sql_file"),
    _fixture_cases(),
    ids=[f"{rule_id}/{path.name}" for rule_id, path in _fixture_cases()],
)
def test_fixture(rule_id: str, sql_file: Path) -> None:
    result = analyze_sql(sql_file.read_text(encoding="utf-8"))
    fired = [f for f in result.findings if f.rule_id == rule_id]
    assert result.parse_errors == 0
    if sql_file.name.startswith("bad-"):
        assert fired, f"{rule_id} should fire on {sql_file.name}"
        for finding in fired:  # The bilingual HTML report needs every message in Spanish.
            assert finding.message_es
            assert finding.message_es != finding.message
            assert finding.suggestion_es
            assert finding.suggestion_es != finding.suggestion
    elif sql_file.name.startswith("good-"):
        assert not fired, f"{rule_id} should not fire on {sql_file.name}: {fired}"
    else:
        pytest.fail(f"Fixture names must start with bad- or good-: {sql_file.name}")
