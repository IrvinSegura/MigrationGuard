"""What online mode knows about the target database: relation sizes and function volatility."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum


class Volatility(StrEnum):
    # The letters of pg_proc.provolatile.
    IMMUTABLE = "i"
    STABLE = "s"
    VOLATILE = "v"


class RelationKind(StrEnum):
    TABLE = "table"
    PARTITIONED_TABLE = "partitioned table"
    MATERIALIZED_VIEW = "materialized view"
    INDEX = "index"
    PARTITIONED_INDEX = "partitioned index"


@dataclass(frozen=True)
class RelationStats:
    schema: str
    name: str
    kind: RelationKind
    # Planner estimate (reltuples), or live tuples from statistics before the first ANALYZE;
    # for a partitioned table, the sum over its partitions.
    rows: int
    # Table plus TOAST and indexes (pg_total_relation_size); the index itself for an index.
    total_bytes: int

    @property
    def qualified_name(self) -> str:
        return f"{self.schema}.{self.name}"


@dataclass(frozen=True)
class Catalog:
    server_version_num: int
    # Schemas of the connection's search_path, in order, used for unqualified names.
    search_path: tuple[str, ...] = ("public",)
    relations: Mapping[tuple[str, str], RelationStats] = field(default_factory=dict)
    # Strongest volatility over every overload of each function name.
    functions: Mapping[str, Volatility] = field(default_factory=dict)

    @property
    def major_version(self) -> int:
        return self.server_version_num // 10000

    def relation(self, name: str) -> RelationStats | None:
        """Resolve ``table`` through the search_path, or ``schema.table`` directly."""
        if "." in name:
            schema, relation = name.rsplit(".", 1)
            return self.relations.get((schema, relation))
        for schema in self.search_path:
            stats = self.relations.get((schema, name))
            if stats is not None:
                return stats
        return None

    def volatility(self, function: str) -> Volatility | None:
        return self.functions.get(function.lower())
