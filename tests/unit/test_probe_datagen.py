from __future__ import annotations

import pytest

from migrationguard.probe.datagen import (
    Column,
    ForeignKey,
    Generator,
    TableShape,
    existing_rows_insert,
    quote_ident,
    value_expression,
)
from migrationguard.probe.models import ProbeError


def _column(name: str, type_sql: str, base: str, **extra: object) -> Column:
    defaults: dict[str, object] = {"kind": "b", "category": "N"}
    defaults.update(extra)
    return Column(name=name, type_sql=type_sql, base_type=base, **defaults)  # type: ignore[arg-type]


PRODUCTS = TableShape(
    "products",
    (
        _column("id", "bigint", "int8", not_null=True, has_default=True, identity="a"),
        _column("name", "text", "text", category="S", not_null=True),
    ),
)
PRICES = TableShape(
    "prices",
    (
        _column("id", "bigint", "int8", not_null=True, identity="a"),
        _column("product_id", "bigint", "int8", not_null=True),
        _column("currency", "character(3)", "bpchar", category="S"),
        _column("total", "numeric", "numeric", generated="s"),
    ),
    (ForeignKey(("product_id",), "products", ("id",)),),
)


def test_values_are_cast_to_the_column_type() -> None:
    column = _column("code", "character varying(5)", "varchar", category="S")

    assert value_expression(column) == "CAST(md5((g)::text) AS character varying(5))"


def test_enums_cycle_through_their_labels() -> None:
    column = _column("status", "order_status", "order_status", kind="e", category="E")

    expression = value_expression(column, "s.g")

    assert expression is not None
    assert "enum_range(NULL::order_status)" in expression
    assert "s.g" in expression


def test_domains_use_their_base_type() -> None:
    column = _column("email", "email_address", "text", kind="d", category="S")

    assert value_expression(column) == "CAST(md5((g)::text) AS email_address)"


def test_unknown_types_have_no_generator() -> None:
    assert value_expression(_column("area", "polygon", "polygon", category="G")) is None


def test_foreign_keys_point_at_a_generated_parent_row() -> None:
    generator = Generator({"prices": PRICES, "products": PRODUCTS}, {"prices": 10, "products": 3})

    columns = dict(generator.columns("prices"))

    assert columns['"product_id"'] == "CAST(CAST((((g) - 1) % 3 + 1) AS bigint) AS bigint)"
    assert '"total"' not in columns  # Generated columns compute themselves.


def test_insert_series_overrides_identity_columns() -> None:
    generator = Generator({"products": PRODUCTS}, {"products": 3})

    sql = generator.insert_series("products", 1, 3)

    assert sql.startswith('INSERT INTO products ("id", "name") OVERRIDING SYSTEM VALUE SELECT ')
    assert sql.endswith("FROM generate_series(1, 3) AS s(g)")


def test_one_row_insert_escapes_the_modulo_operator() -> None:
    generator = Generator({"prices": PRICES, "products": PRODUCTS}, {"prices": 10, "products": 3})

    sql = generator.insert_one("prices")

    assert "%%" in sql
    assert sql.endswith("FROM (SELECT %s::bigint AS g) AS s")
    assert sql.count("%s") == 1


def test_nullable_or_defaulted_unknown_columns_are_left_out() -> None:
    shape = TableShape(
        "shapes",
        (
            _column("id", "integer", "int4"),
            _column("area", "polygon", "polygon", category="G"),
            _column("box", "box", "box", category="G", not_null=True, has_default=True),
        ),
    )

    assert [name for name, _ in Generator({"shapes": shape}, {"shapes": 1}).columns("shapes")] == [
        '"id"'
    ]


def test_required_unknown_column_asks_for_a_seed() -> None:
    shape = TableShape(
        "shapes", (_column("area", "polygon", "polygon", category="G", not_null=True),)
    )

    with pytest.raises(ProbeError, match=r"area .*--seed"):
        Generator({"shapes": shape}, {"shapes": 1}).columns("shapes")


def test_seeded_tables_reference_an_existing_parent_row() -> None:
    sql = existing_rows_insert(PRICES, {"prices": PRICES, "products": PRODUCTS})

    assert '(SELECT "id" FROM products ORDER BY "id" LIMIT 1)' in sql
    assert sql.endswith("FROM (SELECT %s::bigint AS g) AS s")


def test_quote_ident_doubles_quotes() -> None:
    assert quote_ident('we"ird') == '"we""ird"'
