"""Each rule has a docs page, and the page's SQL examples behave as documented."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from conftest import analyze_sql
from migrationguard.i18n import Text
from migrationguard.rules.base import Rule
from migrationguard.rules.registry import all_rules

DOCS = Path(__file__).parents[2] / "docs" / "rules"
_SECTION_SQL = r"^## {heading}\s*\n+```sql\n(?P<sql>.*?)\n```"
# Rules about how the tool runs the SQL: the bad example runs under these unit settings.
_BAD_UNIT: dict[str, dict[str, Text]] = {
    "MG017": {"open_transaction_holder": Text(en="a lock", es="un lock")}
}


def _example(page: str, heading: str) -> str:
    match = re.search(_SECTION_SQL.format(heading=heading), page, re.M | re.S)
    assert match, f"missing '## {heading}' section with a ```sql block"
    return match.group("sql")


@pytest.mark.parametrize("rule_cls", all_rules(), ids=lambda cls: cls.id)
def test_rule_has_a_docs_page(rule_cls: type[Rule]) -> None:
    page = (DOCS / f"{rule_cls.id}.md").read_text(encoding="utf-8")

    assert page.startswith(f"# {rule_cls.id} `{rule_cls.name}`")
    for heading in ("What it detects", "Why it is dangerous", "Notes", "References"):
        assert f"## {heading}" in page


@pytest.mark.parametrize("rule_cls", all_rules(), ids=lambda cls: cls.id)
def test_bad_example_fires_and_good_example_does_not(rule_cls: type[Rule]) -> None:
    page = (DOCS / f"{rule_cls.id}.md").read_text(encoding="utf-8")

    bad = analyze_sql(_example(page, "Bad"), **_BAD_UNIT.get(rule_cls.id, {}))  # type: ignore[arg-type]
    good = analyze_sql(_example(page, "Good"))

    assert any(f.rule_id == rule_cls.id for f in bad.findings), "Bad example does not fire"
    assert not any(f.rule_id == rule_cls.id for f in good.findings), "Good example fires"
    assert not any(f.rule_id.startswith("MG99") for f in good.findings), good.findings
