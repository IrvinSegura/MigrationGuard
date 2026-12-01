"""Read the catalog of the target database. Read-only: online mode never changes anything.

The connection is opened with ``default_transaction_read_only`` and a short statement
timeout, and every query reads system catalogs only, so a user with CONNECT privilege is
enough (see "Technical decisions" in the README).
"""

from __future__ import annotations

from typing import Any

from migrationguard.catalog.models import Catalog, RelationKind, RelationStats, Volatility

CONNECT_TIMEOUT_SECONDS = 10
STATEMENT_TIMEOUT_MS = 15_000

_KINDS = {
    "r": RelationKind.TABLE,
    "p": RelationKind.PARTITIONED_TABLE,
    "m": RelationKind.MATERIALIZED_VIEW,
    "i": RelationKind.INDEX,
    "I": RelationKind.PARTITIONED_INDEX,
}

# Partitioned relations have no storage of their own: their size is the sum of the leaves.
# reltuples (the planner estimate) is -1 before the first ANALYZE on PostgreSQL 14+ and 0 on
# older versions; then the live-tuple counter of the statistics system is used instead.
RELATIONS_SQL = """
WITH rel AS (
    SELECT c.oid, n.nspname AS schema_name, c.relname AS name, c.relkind::text AS kind
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE c.relkind IN ('r', 'p', 'm', 'i', 'I')
      AND n.nspname NOT IN ('pg_catalog', 'information_schema')
      AND n.nspname !~ '^pg_(toast|temp)'
),
leaf AS (
    SELECT r.oid AS root, r.oid AS oid FROM rel r WHERE r.kind NOT IN ('p', 'I')
    UNION ALL
    SELECT r.oid, t.relid
    FROM rel r, pg_partition_tree(r.oid) t
    WHERE r.kind IN ('p', 'I') AND t.isleaf
)
SELECT r.schema_name,
       r.name,
       r.kind,
       coalesce(sum(CASE WHEN lc.reltuples > 0 THEN lc.reltuples
                         ELSE coalesce(s.n_live_tup, 0) END), 0)::bigint,
       coalesce(sum(CASE WHEN lc.relkind = 'i' THEN pg_relation_size(lc.oid)
                         ELSE pg_total_relation_size(lc.oid) END), 0)::bigint
FROM rel r
LEFT JOIN leaf l ON l.root = r.oid
LEFT JOIN pg_class lc ON lc.oid = l.oid
LEFT JOIN pg_stat_all_tables s ON s.relid = lc.oid
GROUP BY r.schema_name, r.name, r.kind
"""

# 'i' < 's' < 'v', so max() is the strongest volatility among the overloads.
FUNCTIONS_SQL = "SELECT proname, max(provolatile::text) FROM pg_proc GROUP BY proname"

SEARCH_PATH_SQL = "SELECT current_schemas(false)"


class CatalogError(Exception):
    """Raised when the database cannot be read (exit code 2)."""


def build_catalog(
    server_version_num: int,
    search_path: list[str],
    relation_rows: list[tuple[Any, ...]],
    function_rows: list[tuple[Any, ...]],
) -> Catalog:
    relations = {
        (schema, name): RelationStats(
            schema=schema,
            name=name,
            kind=_KINDS[kind],
            rows=int(rows),
            total_bytes=int(total_bytes),
        )
        for schema, name, kind, rows, total_bytes in relation_rows
    }
    functions = {str(name).lower(): Volatility(volatility) for name, volatility in function_rows}
    return Catalog(
        server_version_num=server_version_num,
        search_path=tuple(search_path),
        relations=relations,
        functions=functions,
    )


def introspect(database_url: str) -> Catalog:
    """Connect to ``database_url`` (a libpq URL or DSN) and read what online mode needs."""
    try:
        import psycopg  # noqa: PLC0415 - optional dependency, only needed in online mode
    except ImportError as error:
        raise CatalogError(
            "Online mode needs psycopg: pip install 'migrationguard[online]'"
        ) from error

    try:
        with psycopg.connect(
            database_url,
            connect_timeout=CONNECT_TIMEOUT_SECONDS,
            application_name="migrationguard",
            options=(
                f"-c default_transaction_read_only=on -c statement_timeout={STATEMENT_TIMEOUT_MS}"
            ),
        ) as connection:
            connection.read_only = True
            with connection.cursor() as cursor:
                cursor.execute(SEARCH_PATH_SQL)
                row = cursor.fetchone()
                search_path = list(row[0]) if row and row[0] else []
                relation_rows = cursor.execute(RELATIONS_SQL).fetchall()
                function_rows = cursor.execute(FUNCTIONS_SQL).fetchall()
            server_version_num = connection.info.server_version
            connection.rollback()  # Nothing was written; end the read-only transaction.
    except psycopg.Error as error:
        raise CatalogError(f"Cannot read the database catalog: {error}".strip()) from error
    return build_catalog(server_version_num, search_path, relation_rows, function_rows)
