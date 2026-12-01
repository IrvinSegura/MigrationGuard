"""Generate rows for the tables a migration locks, from their real columns.

Every value is a function of one row index ``g``, so a foreign key can point at the row of
the parent table generated for the same index modulo its size: the data is consistent
without reading anything back. Loads run with ``session_replication_role = replica``, so
the order of the tables does not matter (not even for cycles); the values are valid anyway.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any, Protocol

from migrationguard.probe.models import ProbeError

# Load clients insert from this index on, far from the generated rows and from the values a
# sequence hands out (sequences are moved past the generated rows after the load).
LOAD_INDEX_BASE = 500_000_000
# Foreign-key parents that the migration does not lock get at most this many rows.
PARENT_ROWS_CAP = 100_000
LOAD_CHUNK_ROWS = 1_000_000


class Cursor(Protocol):
    def execute(self, query: str, params: Any = ..., /) -> Any: ...
    def fetchall(self) -> list[tuple[Any, ...]]: ...
    def fetchone(self) -> tuple[Any, ...] | None: ...


@dataclass(frozen=True)
class Column:
    name: str
    type_sql: str  # format_type(): "character varying(20)", "numeric(10,2)", "my_enum"...
    base_type: str  # pg_type.typname of the type, or of the domain's base type
    kind: str  # pg_type.typtype of the declared type: b base, d domain, e enum...
    category: str  # pg_type.typcategory of the base type
    not_null: bool = False
    has_default: bool = False
    identity: str = ""  # "a" ALWAYS, "d" BY DEFAULT
    generated: str = ""  # "s" STORED, "v" VIRTUAL (PostgreSQL 18)


@dataclass(frozen=True)
class ForeignKey:
    columns: tuple[str, ...]
    parent: str
    parent_columns: tuple[str, ...]


@dataclass(frozen=True)
class TableShape:
    name: str  # regclass text: quoted when needed and schema-qualified when not visible
    columns: tuple[Column, ...]
    foreign_keys: tuple[ForeignKey, ...] = ()
    sequences: tuple[tuple[str, str], ...] = ()  # (column, sequence) owned by the table

    def column(self, name: str) -> Column | None:
        return next((c for c in self.columns if c.name == name), None)


def quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


# Expressions per base type; ``{g}`` is the row index. Text values are distinct per index,
# so unique constraints hold; times move one second per row.
_BY_TYPE: dict[str, str] = {
    "int2": "({g}) % 32767",
    "int4": "{g}",
    "int8": "{g}",
    "oid": "{g}",
    "numeric": "(({g}) % 100) / 100.0",
    "float4": "(({g}) % 100000) / 100.0",
    "float8": "(({g}) % 100000) / 100.0",
    "money": "((({g}) % 100000) / 100.0)::numeric",
    "bool": "({g}) % 2 = 0",
    "date": "date '2020-01-01' + (({g}) % 3650)::int",
    "timestamp": "timestamp '2020-01-01' + ({g}) * interval '1 second'",
    "timestamptz": "timestamptz '2020-01-01 00:00:00+00' + ({g}) * interval '1 second'",
    "time": "time '00:00' + (({g}) % 86400) * interval '1 second'",
    "timetz": "(time '00:00' + (({g}) % 86400) * interval '1 second')::timetz",
    "interval": "({g}) * interval '1 second'",
    "uuid": "md5(({g})::text)::uuid",
    "json": "json_build_object('n', {g})",
    "jsonb": "jsonb_build_object('n', {g})",
    "bytea": "decode(md5(({g})::text), 'hex')",
    "inet": "'10.0.0.0'::inet + (({g}) % 16777216)",
}
_BY_CATEGORY: dict[str, str] = {
    "S": "md5(({g})::text)",  # text, varchar, char, name, citext...
    "N": "({g}) % 100",
    "B": "({g}) % 2 = 0",
    "A": "'{{}}'",  # Arrays: empty.
}


def value_expression(column: Column, index: str = "g") -> str | None:
    """SQL for the value of ``column`` in row ``index``, cast to the column type."""
    if column.kind == "e":
        labels = f"enum_range(NULL::{column.type_sql})"
        expression = f"({labels})[1 + (({index}) % array_length({labels}, 1))]"
    else:
        template = _BY_TYPE.get(column.base_type) or _BY_CATEGORY.get(column.category)
        if template is None:
            return None
        expression = template.format(g=index)
    # The explicit cast truncates text to varchar(n) and applies domains and numeric(p, s).
    return f"CAST({expression} AS {column.type_sql})"


def _wrapped(index: str, rows: int) -> str:
    """Index of the parent row that child row ``index`` points at."""
    return f"((({index}) - 1) % {max(rows, 1)} + 1)"


@dataclass(frozen=True)
class Generator:
    """Builds row expressions for a set of tables filled together."""

    shapes: Mapping[str, TableShape]
    rows: Mapping[str, int]  # Tables generated here and their row counts.

    def column_expression(self, table: str, column: Column, index: str, depth: int = 0) -> str:
        shape = self.shapes[table]
        for foreign_key in shape.foreign_keys:
            if column.name not in foreign_key.columns or depth > 8:
                continue
            parent_column_name = foreign_key.parent_columns[foreign_key.columns.index(column.name)]
            parent = self.shapes.get(foreign_key.parent)
            parent_column = parent.column(parent_column_name) if parent else None
            if parent is None or parent_column is None or foreign_key.parent not in self.rows:
                break
            parent_index = _wrapped(index, self.rows[foreign_key.parent])
            parent_value = self.column_expression(
                foreign_key.parent, parent_column, parent_index, depth + 1
            )
            return f"CAST({parent_value} AS {column.type_sql})"
        expression = value_expression(column, index)
        if expression is None:
            raise ProbeError(
                f"cannot generate values for column {column.name} ({column.type_sql}) of "
                f"{table}; load the data yourself with --seed"
            )
        return expression

    def columns(self, table: str, index: str = "g") -> list[tuple[str, str]]:
        """(quoted column, expression) for every column that gets an explicit value."""
        values: list[tuple[str, str]] = []
        for column in self.shapes[table].columns:
            if column.generated:
                continue
            try:
                values.append(
                    (quote_ident(column.name), self.column_expression(table, column, index))
                )
            except ProbeError:
                if column.has_default or not column.not_null:
                    continue  # The default, or NULL, is a valid value.
                raise
        return values

    def insert_series(self, table: str, first: int, last: int) -> str:
        return self._insert(table, f"generate_series({first}, {last}) AS s(g)")

    def insert_one(self, table: str) -> str:
        """INSERT of a single row whose index is the ``%s`` parameter."""
        return one_row(self._insert(table, _ONE_ROW))

    def _insert(self, table: str, source: str) -> str:
        values = self.columns(table)
        if not values:
            return f"INSERT INTO {table} SELECT FROM {source}"
        names = ", ".join(name for name, _ in values)
        expressions = ", ".join(expression for _, expression in values)
        # OVERRIDING SYSTEM VALUE lets identity ALWAYS columns take the generated value.
        return (
            f"INSERT INTO {table} ({names}) OVERRIDING SYSTEM VALUE "
            f"SELECT {expressions} FROM {source}"
        )


def existing_rows_insert(shape: TableShape, shapes: Mapping[str, TableShape]) -> str:
    """INSERT of one row for a load client when the data came from --seed.

    Foreign keys point at an existing parent row instead of a generated index; every column
    of a composite key reads the same (first) row.
    """
    values: list[tuple[str, str]] = []
    references: dict[str, str] = {}
    for foreign_key in shape.foreign_keys:
        order = ", ".join(quote_ident(c) for c in foreign_key.parent_columns)
        for child, parent in zip(foreign_key.columns, foreign_key.parent_columns, strict=True):
            references[child] = (
                f"(SELECT {quote_ident(parent)} FROM {foreign_key.parent} ORDER BY {order} LIMIT 1)"
            )
    for column in shape.columns:
        if column.generated:
            continue
        if column.name in references:
            values.append((quote_ident(column.name), references[column.name]))
            continue
        expression = value_expression(column)
        if expression is not None:
            values.append((quote_ident(column.name), expression))
        elif column.not_null and not column.has_default:
            raise ProbeError(f"cannot generate values for column {column.name} of {shape.name}")
    if not values:
        return one_row(f"INSERT INTO {shape.name} SELECT FROM {_ONE_ROW}")
    names = ", ".join(name for name, _ in values)
    expressions = ", ".join(expression for _, expression in values)
    return one_row(
        f"INSERT INTO {shape.name} ({names}) OVERRIDING SYSTEM VALUE "
        f"SELECT {expressions} FROM {_ONE_ROW}"
    )


_ONE_ROW = "__migrationguard_one_row__"


def one_row(statement: str) -> str:
    """Put the one-row source in ``statement``, escaping ``%`` (modulo) for psycopg first."""
    return statement.replace("%", "%%").replace(_ONE_ROW, "(SELECT %s::bigint AS g) AS s")


# --- Catalog reads ---------------------------------------------------------------------

RESOLVE_SQL = """
SELECT c.oid::regclass::text
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relname = %(name)s
  AND c.relkind IN ('r', 'p')
  AND CASE WHEN %(schema)s::text IS NULL THEN pg_table_is_visible(c.oid)
           ELSE n.nspname = %(schema)s END
"""

COLUMNS_SQL = """
SELECT a.attname,
       format_type(a.atttypid, a.atttypmod),
       coalesce(bt.typname, t.typname)::text,
       t.typtype::text,
       coalesce(bt.typcategory, t.typcategory)::text,
       a.attnotnull,
       a.atthasdef,
       a.attidentity::text,
       a.attgenerated::text
FROM pg_attribute a
JOIN pg_type t ON t.oid = a.atttypid
LEFT JOIN pg_type bt ON t.typtype = 'd' AND bt.oid = t.typbasetype
WHERE a.attrelid = %s::regclass AND a.attnum > 0 AND NOT a.attisdropped
ORDER BY a.attnum
"""

FOREIGN_KEYS_SQL = """
SELECT c.confrelid::regclass::text,
       array(SELECT a.attname::text
             FROM unnest(c.conkey) WITH ORDINALITY AS k(attnum, position)
             JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum
             ORDER BY k.position),
       array(SELECT a.attname::text
             FROM unnest(c.confkey) WITH ORDINALITY AS k(attnum, position)
             JOIN pg_attribute a ON a.attrelid = c.confrelid AND a.attnum = k.attnum
             ORDER BY k.position)
FROM pg_constraint c
WHERE c.conrelid = %s::regclass AND c.contype = 'f'
ORDER BY c.conname
"""

SEQUENCES_SQL = """
SELECT a.attname, pg_get_serial_sequence(%(table)s, a.attname)
FROM pg_attribute a
WHERE a.attrelid = %(table)s::regclass AND a.attnum > 0 AND NOT a.attisdropped
  AND pg_get_serial_sequence(%(table)s, a.attname) IS NOT NULL
"""


def resolve_table(cursor: Cursor, name: str) -> str | None:
    """regclass text of table ``name`` (``table`` or ``schema.table``), None if it is not one.

    Names come from the parser, already case-folded, so they are compared as they are.
    """
    schema, _, relation = name.rpartition(".")
    cursor.execute(RESOLVE_SQL, {"name": relation, "schema": schema or None})
    row = cursor.fetchone()
    return str(row[0]) if row else None


def read_shape(cursor: Cursor, table: str) -> TableShape:
    cursor.execute(COLUMNS_SQL, (table,))
    columns = tuple(
        Column(
            name=str(row[0]),
            type_sql=str(row[1]),
            base_type=str(row[2]),
            kind=str(row[3]),
            category=str(row[4]),
            not_null=bool(row[5]),
            has_default=bool(row[6]),
            identity=str(row[7] or ""),
            generated=str(row[8] or ""),
        )
        for row in cursor.fetchall()
    )
    cursor.execute(FOREIGN_KEYS_SQL, (table,))
    foreign_keys = tuple(
        ForeignKey(columns=tuple(cols), parent=str(parent), parent_columns=tuple(parent_cols))
        for parent, cols, parent_cols in cursor.fetchall()
    )
    cursor.execute(SEQUENCES_SQL, {"table": table})
    sequences = tuple((str(column), str(sequence)) for column, sequence in cursor.fetchall())
    return TableShape(table, columns, foreign_keys, sequences)


PRIMARY_KEY_SQL = """
SELECT a.attname::text
FROM pg_index i
JOIN unnest(i.indkey) WITH ORDINALITY AS k(attnum, position) ON true
JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = k.attnum
WHERE i.indrelid = %s::regclass AND i.indisprimary
ORDER BY k.position
"""


def add_foreign_key(
    cursor: Cursor,
    shapes: dict[str, TableShape],
    table: str,
    *,
    columns: tuple[str, ...],
    parent: str,
    parent_columns: tuple[str, ...],
) -> None:
    """Treat a foreign key the migration will add as declared, for the generated data.

    ``table`` and ``parent`` are regclass texts; empty ``parent_columns`` mean its primary key.
    """
    if table not in shapes:
        return
    if not parent_columns:
        cursor.execute(PRIMARY_KEY_SQL, (parent,))
        parent_columns = tuple(str(row[0]) for row in cursor.fetchall())
    if len(parent_columns) != len(columns):
        return  # PostgreSQL will reject the constraint itself; nothing to prepare.
    shape = shapes[table]
    foreign_key = ForeignKey(columns, parent, parent_columns)
    shapes[table] = replace(shape, foreign_keys=(*shape.foreign_keys, foreign_key))
    for name, parent_shape in read_shapes(cursor, [parent], known=shapes).items():
        shapes.setdefault(name, parent_shape)


def read_shapes(
    cursor: Cursor, tables: list[str], known: Mapping[str, TableShape] | None = None
) -> dict[str, TableShape]:
    """Shapes of ``tables`` and of every table they reference, transitively.

    Tables in ``known`` are not read again (nor their references followed).
    """
    shapes: dict[str, TableShape] = {}
    already = known or {}
    pending = [table for table in tables if table not in already]
    while pending:
        table = pending.pop(0)
        if table in shapes or table in already:
            continue
        shape = read_shape(cursor, table)
        shapes[table] = shape
        pending.extend(fk.parent for fk in shape.foreign_keys if fk.parent not in shapes)
    return shapes
