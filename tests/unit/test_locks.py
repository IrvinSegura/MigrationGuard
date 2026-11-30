from __future__ import annotations

import pytest

from migrationguard.analysis.locks import LockLevel, blocks, conflicts, locks_for
from migrationguard.parsing.parser import parse

L = LockLevel


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("CREATE INDEX i ON prices (a)", [("prices", L.SHARE)]),
        ("CREATE INDEX CONCURRENTLY i ON prices (a)", [("prices", L.SHARE_UPDATE_EXCLUSIVE)]),
        ("ALTER TABLE prices ADD COLUMN c text", [("prices", L.ACCESS_EXCLUSIVE)]),
        ("ALTER TABLE prices VALIDATE CONSTRAINT fk", [("prices", L.SHARE_UPDATE_EXCLUSIVE)]),
        (
            "ALTER TABLE prices ADD CONSTRAINT fk FOREIGN KEY (p) REFERENCES products (id)",
            [("prices", L.SHARE_ROW_EXCLUSIVE), ("products", L.SHARE_ROW_EXCLUSIVE)],
        ),
        (
            "ALTER TABLE prices VALIDATE CONSTRAINT fk, ADD COLUMN c text",
            [("prices", L.ACCESS_EXCLUSIVE)],  # The strongest sub-command wins.
        ),
        ("ALTER TABLE p DETACH PARTITION p1 CONCURRENTLY", [("p", L.SHARE_UPDATE_EXCLUSIVE)]),
        ("DROP TABLE a, app.b", [("a", L.ACCESS_EXCLUSIVE), ("app.b", L.ACCESS_EXCLUSIVE)]),
        ("DROP INDEX CONCURRENTLY i", [("i", L.SHARE_UPDATE_EXCLUSIVE)]),
        ("ALTER TABLE prices RENAME TO p2", [("prices", L.ACCESS_EXCLUSIVE)]),
        ("ALTER INDEX i RENAME TO j", [("i", L.SHARE_UPDATE_EXCLUSIVE)]),
        ("TRUNCATE prices", [("prices", L.ACCESS_EXCLUSIVE)]),
        ("VACUUM FULL prices", [("prices", L.ACCESS_EXCLUSIVE)]),
        ("VACUUM prices", [("prices", L.SHARE_UPDATE_EXCLUSIVE)]),
        ("CLUSTER prices USING i", [("prices", L.ACCESS_EXCLUSIVE)]),
        ("REINDEX TABLE prices", [("prices", L.SHARE)]),
        ("REINDEX INDEX i", [("i", L.ACCESS_EXCLUSIVE)]),
        ("REINDEX TABLE CONCURRENTLY prices", [("prices", L.SHARE_UPDATE_EXCLUSIVE)]),
        ("REFRESH MATERIALIZED VIEW mv", [("mv", L.ACCESS_EXCLUSIVE)]),
        ("REFRESH MATERIALIZED VIEW CONCURRENTLY mv", [("mv", L.EXCLUSIVE)]),
        (
            "CREATE TRIGGER t AFTER INSERT ON prices FOR EACH ROW EXECUTE FUNCTION f()",
            [("prices", L.SHARE_ROW_EXCLUSIVE)],
        ),
        ("UPDATE prices SET a = 1", [("prices", L.ROW_EXCLUSIVE)]),
        ("SELECT 1", []),
    ],
)
def test_locks_for_statement(sql: str, expected: list[tuple[str, LockLevel]]) -> None:
    (stmt,) = parse(sql)

    assert [(lock.relation, lock.level) for lock in locks_for(stmt.node)] == expected


def test_share_blocks_writes_but_not_reads() -> None:
    assert blocks(LockLevel.SHARE) == ["INSERT", "UPDATE", "DELETE"]


def test_access_exclusive_blocks_everything() -> None:
    assert blocks(LockLevel.ACCESS_EXCLUSIVE) == [
        "SELECT",
        "SELECT FOR UPDATE",
        "INSERT",
        "UPDATE",
        "DELETE",
    ]


def test_conflict_matrix_is_symmetric() -> None:
    for held in LockLevel:
        for requested in LockLevel:
            assert conflicts(held, requested) == conflicts(requested, held), (held, requested)
