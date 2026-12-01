"""Online mode without a database: a hand-built catalog drives the risk scorer and rules."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from rich.console import Console
from typer.testing import CliRunner

from conftest import analyze_sql
from migrationguard.analysis.locks import LockLevel
from migrationguard.catalog.introspector import CatalogError, build_catalog
from migrationguard.catalog.models import Catalog, RelationKind, RelationStats, Volatility
from migrationguard.cli import online
from migrationguard.cli.app import app
from migrationguard.cli.exit_codes import ExitCode
from migrationguard.config.models import Settings
from migrationguard.reporting.risk_text import (
    describe_risk,
    human_bytes,
    human_duration,
    human_rows,
)
from migrationguard.risk.models import Operation
from migrationguard.risk.scorer import estimated_seconds, risk_score, size_factor
from migrationguard.rules.severity import Severity

GIB = 1024**3


def _stats(name: str, rows: int, total_bytes: int, schema: str = "public") -> RelationStats:
    return RelationStats(schema, name, RelationKind.TABLE, rows, total_bytes)


CATALOG = Catalog(
    server_version_num=170004,
    search_path=("app", "public"),
    relations={
        ("public", "tiny"): _stats("tiny", 120, 16_384),
        ("public", "medium"): _stats("medium", 200_000, 40 * 1024**2),
        ("public", "prices"): _stats("prices", 80_000_000, 11 * GIB),
        ("app", "prices"): _stats("prices", 50, 8_192, schema="app"),
    },
    functions={
        "random": Volatility.VOLATILE,
        "now": Volatility.STABLE,
        "app_uuid": Volatility.VOLATILE,
        "gen_random_uuid": Volatility.VOLATILE,
    },
)


def _findings(sql: str, **settings: Any) -> dict[str, tuple[Severity, str | None]]:
    result = analyze_sql(sql, catalog=CATALOG, **settings)
    return {f.rule_id: (f.severity, f.risk.table if f.risk else None) for f in result.findings}


def test_small_table_lowers_the_severity_to_info() -> None:
    found = _findings("CREATE INDEX i ON public.tiny (a);")

    assert found == {"MG001": (Severity.INFO, "public.tiny")}


def test_medium_table_keeps_the_rule_severity() -> None:
    found = _findings("CREATE INDEX i ON medium (a);")

    assert found == {"MG001": (Severity.ERROR, "public.medium")}


def test_large_table_raises_a_warning_to_error() -> None:
    found = _findings(
        "SET lock_timeout = '5s';\nALTER TABLE public.prices ALTER COLUMN c SET NOT NULL;"
    )

    assert found == {"MG005": (Severity.ERROR, "public.prices")}


def test_unqualified_names_follow_the_search_path() -> None:
    # "app" comes first in the search_path, and app.prices is tiny.
    found = _findings("CREATE INDEX i ON prices (a);")

    assert found == {"MG001": (Severity.INFO, "app.prices")}


def test_table_missing_from_the_database_is_left_alone() -> None:
    found = _findings("CREATE INDEX i ON not_deployed_yet (a);")

    assert found == {"MG001": (Severity.ERROR, None)}


def test_findings_that_do_not_grow_with_size_are_left_alone() -> None:
    found = _findings("ALTER TABLE public.tiny DROP COLUMN legacy;")

    assert found["MG010"] == (Severity.WARNING, None)
    assert found["MG011"] == (Severity.WARNING, None)


def test_configured_severity_wins_over_the_size_adjustment() -> None:
    found = _findings("CREATE INDEX i ON public.tiny (a);", rules={"MG001": "error"})

    assert found == {"MG001": (Severity.ERROR, "public.tiny")}


def test_thresholds_are_configurable() -> None:
    online = {"small_table_rows": 10, "large_table_rows": 100}

    found = _findings("CREATE INDEX i ON public.tiny (a);", online=online)

    assert found == {"MG001": (Severity.ERROR, "public.tiny")}


def test_thresholds_must_be_ordered() -> None:
    with pytest.raises(ValueError, match="small_table_rows must be lower"):
        Settings.model_validate({"online": {"small_table_rows": 10, "large_table_rows": 10}})


def test_real_volatility_from_pg_proc() -> None:
    # app_uuid() is unknown offline, volatile in this database.
    sql = "ALTER TABLE public.medium ADD COLUMN id uuid DEFAULT app_uuid();"

    assert "MG003" not in {f.rule_id for f in analyze_sql(sql).findings}
    assert _findings(sql)["MG003"] == (Severity.ERROR, "public.medium")


def test_catalog_volatility_overrides_the_builtin_list() -> None:
    catalog = Catalog(server_version_num=170000, functions={"random": Volatility.STABLE})
    sql = "ALTER TABLE t ADD COLUMN r float DEFAULT random();"

    found = analyze_sql(sql, catalog=catalog).findings

    assert "MG003" not in {f.rule_id for f in found}


def test_risk_formula() -> None:
    assert size_factor(0) == 0
    assert size_factor(GIB) == pytest.approx(3.0, abs=0.02)
    assert risk_score(LockLevel.ACCESS_EXCLUSIVE, Operation.REWRITE, 10 * GIB) > risk_score(
        LockLevel.SHARE, Operation.INDEX_BUILD, 10 * GIB
    )
    assert estimated_seconds(Operation.REWRITE, 200_000_000, 100) == pytest.approx(4.0)
    assert estimated_seconds(Operation.METADATA, 200_000_000, 100) == 0


def test_risk_is_described_for_people() -> None:
    result = analyze_sql(
        "SET lock_timeout = '5s';\nALTER TABLE public.prices ALTER COLUMN c SET NOT NULL;",
        catalog=CATALOG,
    )

    text = describe_risk(result.findings[0])

    assert text == (
        "public.prices: 80.0M rows / 11.0 GB (online), about 2 min of blocked reads and "
        "writes; severity raised from warning by size."
    )


@pytest.mark.parametrize(
    ("value", "expected"),
    [(1, "1 row"), (950, "950 rows"), (12_300, "12.3k rows"), (2_500_000_000, "2.5B rows")],
)
def test_human_rows(value: int, expected: str) -> None:
    assert human_rows(value) == expected


def test_human_units() -> None:
    assert human_bytes(512) == "512 bytes"
    assert human_bytes(3 * 1024**2) == "3.0 MB"
    assert human_duration(0.2) == "under a second"
    assert human_duration(45) == "about 45 s"
    assert human_duration(600) == "about 10 min"
    assert human_duration(7200) == "about 2.0 h"


def test_build_catalog_from_query_rows() -> None:
    catalog = build_catalog(
        160003,
        ["public"],
        [("public", "orders", "p", 3000, 139_264), ("public", "orders_pkey", "I", 0, 0)],
        [("random", "v"), ("NOW", "s")],
    )

    assert catalog.major_version == 16
    assert catalog.relation("orders") == RelationStats(
        "public", "orders", RelationKind.PARTITIONED_TABLE, 3000, 139_264
    )
    assert catalog.relation("public.orders_pkey") is not None
    assert catalog.volatility("now") == Volatility.STABLE


def test_server_version_replaces_the_default_pg_version(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(online, "introspect", lambda url: Catalog(server_version_num=180001))
    console = Console(file=None, stderr=True)

    _, settings = online.with_catalog("postgresql://x", Settings(), console)
    _, explicit = online.with_catalog("postgresql://x", Settings(pg_version=16), console)

    assert settings.pg_version == 18
    assert explicit.pg_version == 16


def test_unsupported_server_version_is_clamped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(online, "introspect", lambda url: Catalog(server_version_num=120010))

    _, settings = online.with_catalog("postgresql://x", Settings(), Console(stderr=True))

    assert settings.pg_version == 13


@pytest.mark.parametrize("version", [12, 19])
def test_pg_version_outside_the_supported_range_is_rejected(version: int) -> None:
    with pytest.raises(ValueError, match="pg_version"):
        Settings(pg_version=version)


def test_cli_online_mode_adds_risk_to_the_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(online, "introspect", lambda url: CATALOG)
    path = tmp_path / "a.sql"
    path.write_text("CREATE INDEX i ON public.tiny (a);\n", encoding="utf-8")

    result = CliRunner().invoke(
        app,
        ["check", "--format", "json", str(path)],
        env={"MIGRATIONGUARD_DATABASE_URL": "postgresql://u@localhost/db"},
    )

    report = json.loads(result.output)
    assert result.exit_code == ExitCode.OK  # The only finding became info.
    assert report["summary"]["online_server_version"] == 170004
    risk = report["findings"][0]["risk"]
    assert risk["table"] == "public.tiny"
    assert risk["original_severity"] == "error"
    assert risk["sized_severity"] == "info"


def test_cli_catalog_error_is_usage_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(url: str) -> Catalog:
        raise CatalogError("Cannot read the database catalog: connection refused")

    monkeypatch.setattr(online, "introspect", fail)
    path = tmp_path / "a.sql"
    path.write_text("SELECT 1;\n", encoding="utf-8")

    result = CliRunner().invoke(app, ["check", "--database-url", "postgresql://x", str(path)])

    assert result.exit_code == ExitCode.USAGE_ERROR
    assert "connection refused" in result.output


def test_pg_version_changes_the_suggestions() -> None:
    sql = "ALTER TABLE prices ALTER COLUMN currency SET NOT NULL;"

    pg17 = analyze_sql(sql, pg_version=17).findings[0].suggestion
    pg18 = analyze_sql(sql, pg_version=18).findings[0].suggestion

    assert "CHECK (currency IS NOT NULL) NOT VALID" in pg17
    assert "NOT NULL currency NOT VALID" in pg18


def test_not_null_constraint_is_only_checked_on_pg18() -> None:
    sql = "ALTER TABLE prices ADD CONSTRAINT nn NOT NULL currency;"

    assert "MG005" not in {f.rule_id for f in analyze_sql(sql, pg_version=17).findings}
    assert "MG005" in {f.rule_id for f in analyze_sql(sql, pg_version=18).findings}
