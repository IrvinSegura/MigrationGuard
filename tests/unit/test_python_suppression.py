"""``# migrationguard:ignore`` comments in Alembic revisions, without running Alembic."""

from __future__ import annotations

from pathlib import Path

from migrationguard.analysis.engine import AnalysisResult, analyze
from migrationguard.config.models import Settings
from migrationguard.rules.registry import enabled_rules
from migrationguard.sources.base import MigrationUnit

INDEX = "CREATE INDEX {name} ON prices (product_id);\n\n"


def _analyze(python_source: str, calls: list[tuple[str, tuple[int, ...]]]) -> AnalysisResult:
    """Build a unit as Alembic would: one SQL chunk per call, tagged with its .py lines."""
    sql, chunks = "", []
    for statement, lines in calls:
        chunks.append((len(sql), lines))
        sql += statement
    unit = MigrationUnit(
        id="0002",
        source_file=Path("versions/0002_index.py"),
        sql=sql,
        transactional=True,
        generated=True,
        chunks=tuple(chunks),
        python_source=python_source,
    )
    settings = Settings()
    return analyze([unit], enabled_rules(settings), settings)


def _found(result: AnalysisResult) -> list[tuple[str, int, int, bool]]:
    return sorted((f.rule_id, f.line, f.column, f.generated) for f in result.findings)


def test_findings_point_at_the_python_call() -> None:
    source = 'def upgrade():\n    op.create_index("a", "prices", ["product_id"])\n'

    result = _analyze(source, [(INDEX.format(name="a"), (2,))])

    assert _found(result) == [("MG001", 2, 5, False)]


def test_sql_written_by_alembic_itself_keeps_the_generated_line() -> None:
    result = _analyze("def upgrade():\n    pass\n", [(INDEX.format(name="a"), ())])

    assert _found(result) == [("MG001", 1, 1, True)]


def test_comment_above_covers_the_next_call() -> None:
    source = (
        "def upgrade():\n"
        '    # migrationguard:ignore MG001 reason="tiny table"\n'
        '    op.create_index("a", "prices", ["product_id"])\n'
        '    op.create_index("b", "prices", ["product_id"])\n'
    )

    result = _analyze(source, [(INDEX.format(name="a"), (3,)), (INDEX.format(name="b"), (4,))])

    assert _found(result) == [("MG001", 4, 5, False)]
    assert result.suppressed == 1


def test_trailing_comment_inside_a_multi_line_call() -> None:
    source = (
        "def upgrade():\n"
        "    op.create_index(\n"
        '        "a",  # migrationguard:ignore MG001 reason="tiny table"\n'
        '        "prices",\n'
        '        ["product_id"],\n'
        "    )\n"
    )

    result = _analyze(source, [(INDEX.format(name="a"), (2,))])

    assert result.findings == []
    assert result.suppressed == 1


def test_comment_above_a_with_block_covers_everything_inside() -> None:
    source = (
        "def upgrade():\n"
        '    # migrationguard:ignore MG001 reason="tiny tables"\n'
        "    with batch():\n"
        '        op.create_index("a", "prices", ["product_id"])\n'
        '        op.create_index("b", "prices", ["product_id"])\n'
    )

    result = _analyze(source, [(INDEX.format(name="a"), (4,)), (INDEX.format(name="b"), (5,))])

    assert result.findings == []
    assert result.suppressed == 2


def test_comment_above_a_helper_call_covers_sql_from_inside_the_helper() -> None:
    source = (
        "def _index(name):\n"
        '    op.create_index(name, "prices", ["product_id"])\n'
        "\n"
        "def upgrade():\n"
        '    # migrationguard:ignore MG001 reason="tiny table"\n'
        '    _index("a")\n'
    )

    result = _analyze(source, [(INDEX.format(name="a"), (2, 6))])

    assert result.findings == []


def test_problems_are_reported_at_the_python_comment() -> None:
    source = (
        "def upgrade():\n"
        "    # migrationguard:ignore MG001\n"
        '    op.create_index("a", "prices", ["product_id"])\n'
        '    # migrationguard:ignore MG012 reason="nothing is dropped"\n'
        '    op.create_index("b", "prices", ["product_id"])\n'
    )

    result = _analyze(source, [(INDEX.format(name="a"), (3,)), (INDEX.format(name="b"), (5,))])

    assert _found(result) == [
        ("MG001", 3, 5, False),
        ("MG001", 5, 5, False),
        ("MG998", 4, 5, False),
        ("MG999", 2, 5, False),
    ]


def test_comment_with_no_statement_after_it_is_invalid() -> None:
    source = 'def upgrade():\n    op.create_index("a", "prices", ["product_id"])\n'
    source += '# migrationguard:ignore MG001 reason="too late"\n'

    result = _analyze(source, [(INDEX.format(name="a"), (2,))])

    assert [f.rule_id for f in result.findings] == ["MG999", "MG001"]


def test_sql_comment_inside_op_execute_is_reported_at_the_call() -> None:
    source = "def upgrade():\n    op.execute(SQL)\n"
    sql = "-- migrationguard:ignore MG001\n" + INDEX.format(name="a")

    result = _analyze(source, [(sql, (2,))])

    assert _found(result) == [("MG001", 2, 5, False), ("MG999", 2, 5, False)]


def test_unparsable_python_source_is_ignored() -> None:
    source = 'def upgrade(:\n    # migrationguard:ignore MG001 reason="x"\n'

    result = _analyze(source, [(INDEX.format(name="a"), (2,))])

    assert [f.rule_id for f in result.findings] == ["MG001"]
