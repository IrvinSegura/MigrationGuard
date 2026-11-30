"""Built-in functions whose volatility decides whether ADD COLUMN rewrites the table."""

from __future__ import annotations

from pglast import ast
from pglast.visitors import Visitor

from migrationguard.analysis.names import qualified_names
from migrationguard.catalog.models import Catalog, Volatility

# VOLATILE built-ins commonly used as column defaults. STABLE ones such as now() are
# evaluated once since PostgreSQL 11, so they do not trigger a rewrite.
KNOWN_VOLATILE_FUNCTIONS = frozenset(
    {
        "random",
        "gen_random_uuid",
        "uuid_generate_v1",
        "uuid_generate_v1mc",
        "uuid_generate_v4",
        "uuidv4",
        "uuidv7",
        "clock_timestamp",
        "timeofday",
        "nextval",
        "txid_current",
    }
)

# Pseudo-types that expand to a sequence plus DEFAULT nextval(...).
SERIAL_TYPES = frozenset({"serial", "serial2", "serial4", "serial8", "smallserial", "bigserial"})


class _FunctionCollector(Visitor):
    def __init__(self) -> None:
        super().__init__()
        self.names: list[str] = []

    def visit_FuncCall(self, ancestors: object, node: ast.FuncCall) -> None:  # noqa: N802
        parts = qualified_names(node.funcname)
        if parts:
            self.names.append(parts[-1].lower())


def is_volatile(function: str, catalog: Catalog | None = None) -> bool:
    """The database's own pg_proc answer in online mode; the built-in list otherwise."""
    if catalog is not None:
        volatility = catalog.volatility(function)
        if volatility is not None:
            return volatility == Volatility.VOLATILE
    return function in KNOWN_VOLATILE_FUNCTIONS


def volatile_calls(expression: ast.Node, catalog: Catalog | None = None) -> list[str]:
    """Return the volatile functions called anywhere inside ``expression``."""
    collector = _FunctionCollector()
    collector(expression)
    return [name for name in collector.names if is_volatile(name, catalog)]
