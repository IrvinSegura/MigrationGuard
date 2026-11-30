from __future__ import annotations

from conftest import analyze_sql

INDEX = "CREATE INDEX idx ON prices (product_id);"


def _ids(sql: str) -> list[str]:
    return [f.rule_id for f in analyze_sql(sql).findings]


def test_comment_above_suppresses_next_statement() -> None:
    result = analyze_sql(f'-- migrationguard:ignore MG001 reason="tiny table"\n{INDEX}')

    assert result.findings == []
    assert result.suppressed == 1


def test_trailing_comment_suppresses_its_own_statement() -> None:
    sql = (
        "ALTER TABLE prices\n"
        '    ADD CONSTRAINT fk FOREIGN KEY (p) REFERENCES products (id); -- migrationguard:ignore MG006 reason="approved in #42"\n'  # noqa: E501
        f"{INDEX}\n"
    )

    assert _ids(sql) == ["MG001"]


def test_block_comment_and_several_ids() -> None:
    sql = (
        '/* migrationguard:ignore MG003, MG010 reason="backfilled table" */\n'
        "ALTER TABLE prices ADD COLUMN id uuid DEFAULT gen_random_uuid();"
    )

    result = analyze_sql(sql)

    assert result.findings == []
    assert result.suppressed == 2


def test_only_the_next_statement_is_covered() -> None:
    sql = f'-- migrationguard:ignore MG001 reason="tiny table"\n{INDEX}\n{INDEX}'

    assert _ids(sql) == ["MG001"]


def test_missing_reason_is_reported_and_not_applied() -> None:
    sql = f"-- migrationguard:ignore MG001\n{INDEX}"

    assert sorted(_ids(sql)) == ["MG001", "MG999"]


def test_empty_reason_is_rejected() -> None:
    sql = f'-- migrationguard:ignore MG001 reason="  "\n{INDEX}'

    assert sorted(_ids(sql)) == ["MG001", "MG999"]


def test_unknown_rule_is_reported_but_known_ones_still_apply() -> None:
    sql = f'-- migrationguard:ignore MG001, MG777 reason="tiny table"\n{INDEX}'

    result = analyze_sql(sql)

    assert [f.rule_id for f in result.findings] == ["MG999"]
    assert "MG777" in result.findings[0].message
    assert result.suppressed == 1


def test_directive_without_ids_is_reported() -> None:
    assert sorted(_ids(f'-- migrationguard:ignore reason="x"\n{INDEX}')) == ["MG001", "MG999"]


def test_comment_with_no_statement_after_it() -> None:
    sql = f'{INDEX}\n-- migrationguard:ignore MG001 reason="too late"\n'

    assert sorted(_ids(sql)) == ["MG001", "MG999"]


def test_unused_suppression_is_reported_as_info() -> None:
    sql = (
        '-- migrationguard:ignore MG001 reason="tiny table"\nCREATE INDEX CONCURRENTLY i ON t (a);'
    )

    result = analyze_sql(sql)

    assert [(f.rule_id, f.severity.value) for f in result.findings] == [("MG998", "info")]


def test_directive_inside_a_string_is_ignored() -> None:
    sql = f"SELECT '-- migrationguard:ignore MG001 reason=\"no\"';\n{INDEX}"

    assert _ids(sql) == ["MG001"]


def test_ids_are_case_insensitive() -> None:
    sql = f'-- MigrationGuard:Ignore mg001 reason="tiny table"\n{INDEX}'

    assert _ids(sql) == []


def test_suppression_and_parse_problems_are_also_in_spanish() -> None:
    cases = {
        "MG998": f'-- migrationguard:ignore MG006 reason="old"\n{INDEX}',
        "MG999": f"-- migrationguard:ignore MG001\n{INDEX}",
        "MG000": "SELEC 1;",
    }
    for rule_id, sql in cases.items():
        findings = [f for f in analyze_sql(sql).findings if f.rule_id == rule_id]
        assert findings, rule_id
        for finding in findings:  # The bilingual HTML report shows these too.
            assert finding.message_es != finding.message
            assert finding.suggestion_es != finding.suggestion
