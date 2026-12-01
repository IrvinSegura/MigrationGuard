"""probe against real PostgreSQL in Docker.

The scenarios use a long read transaction to make the blocking deterministic: a metadata-only
ALTER TABLE then waits exactly as long as that transaction, whatever the machine's speed.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from migrationguard.config.models import Settings
from migrationguard.probe.models import Operation, ProbeOptions, ProbeResult, Verdict
from migrationguard.probe.plan import build_plan
from migrationguard.probe.runner import run_probe
from migrationguard.sources.raw_sql import load_raw_sql

IMAGE = os.environ.get("MIGRATIONGUARD_TEST_PG_IMAGE", "postgres:17-alpine")
LONG_TRANSACTION = 2.0

SCHEMA = """\
CREATE TYPE order_status AS ENUM ('new', 'paid', 'shipped');
CREATE DOMAIN positive_cents AS integer CHECK (VALUE >= 0);

CREATE TABLE products (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sku varchar(12) NOT NULL UNIQUE,
    region smallint NOT NULL,
    UNIQUE (id, region)
);

CREATE TABLE orders (
    id serial PRIMARY KEY,
    product_id bigint NOT NULL,
    region smallint NOT NULL,
    status order_status NOT NULL,
    amount positive_cents NOT NULL,
    price numeric(8, 2) NOT NULL,
    ratio double precision,
    currency char(3) NOT NULL DEFAULT 'USD',
    paid boolean NOT NULL,
    public_id uuid NOT NULL UNIQUE,
    payload jsonb NOT NULL,
    raw bytea,
    client inet,
    due date NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    slot time,
    ttl interval,
    tags text[] NOT NULL,
    total numeric GENERATED ALWAYS AS (price * 2) STORED,
    FOREIGN KEY (product_id, region) REFERENCES products (id, region)
);
"""


def _docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    return subprocess.run(["docker", "info"], capture_output=True, check=False).returncode == 0


@pytest.fixture(autouse=True)
def _requirements() -> None:
    if not _docker_available():
        pytest.skip("Docker is not available")
    pytest.importorskip("psycopg")
    pytest.importorskip("testcontainers.community.postgres")


def _probe(tmp_path: Path, migration_sql: str, **options: object) -> ProbeResult:
    schema = tmp_path / "schema.sql"
    schema.write_text(SCHEMA, encoding="utf-8")
    migration = tmp_path / "0002-migration.sql"
    migration.write_text(migration_sql, encoding="utf-8")
    plan = build_plan(load_raw_sql([migration]), None, [schema])
    defaults: dict[str, object] = {
        "rows": 20_000,
        "warmup_seconds": 0.5,
        "cooldown_seconds": 0.5,
        "image": IMAGE,
    }
    defaults.update(options)
    result, _ = run_probe(plan, Settings(), ProbeOptions(**defaults), lambda _: None)  # type: ignore[arg-type]
    return result


def _operation(result: ProbeResult, operation: Operation) -> tuple[float, int]:
    report = next(op for op in result.operations if op.operation is operation)
    errors = report.before.errors + report.during.errors + report.after.errors
    return report.blocked_seconds, errors


def test_a_fast_alter_blocks_everything_behind_a_long_transaction(tmp_path: Path) -> None:
    result = _probe(
        tmp_path,
        "ALTER TABLE orders ADD COLUMN note text;\n",
        long_transaction_seconds=LONG_TRANSACTION,
    )

    writes, write_errors = _operation(result, Operation.WRITE)
    reads, read_errors = _operation(result, Operation.READ)
    assert result.verdict is Verdict.UNSAFE
    assert result.migration_lock_wait_seconds > LONG_TRANSACTION * 0.7
    assert writes > LONG_TRANSACTION * 0.7
    assert reads > LONG_TRANSACTION * 0.7
    assert (write_errors, read_errors) == (0, 0)
    assert result.locks_observed["orders"] == "ACCESS EXCLUSIVE"
    assert {t.name: t.rows for t in result.tables} == {"orders": 20_000, "products": 20_000}
    assert [f.rule_id for f in result.findings] == ["MG010"]


def test_lock_timeout_cuts_the_wait_short(tmp_path: Path) -> None:
    result = _probe(
        tmp_path,
        "SET lock_timeout = '300ms';\nALTER TABLE orders ADD COLUMN note text;\n",
        long_transaction_seconds=LONG_TRANSACTION,
    )

    writes, _ = _operation(result, Operation.WRITE)
    assert result.verdict is Verdict.FAILED
    assert result.error is not None
    assert "lock timeout" in result.error
    assert result.statements[-1].line == 2
    assert writes < 1.0


def test_concurrent_index_blocks_nobody(tmp_path: Path) -> None:
    result = _probe(
        tmp_path,
        "CREATE INDEX CONCURRENTLY idx_orders_due ON orders (due);\n",
        table_rows={"products": 500},
        long_transaction_seconds=LONG_TRANSACTION,
    )

    writes, write_errors = _operation(result, Operation.WRITE)
    reads, read_errors = _operation(result, Operation.READ)
    assert result.verdict is Verdict.SAFE
    assert (writes, reads) == (0.0, 0.0)
    # Every generated INSERT satisfied the types, the domain, the FK and the unique keys.
    assert (write_errors, read_errors) == (0, 0)
    assert {t.name: t.rows for t in result.tables} == {"orders": 20_000, "products": 500}
    # An idle read-committed reader holds no snapshot, so CONCURRENTLY does not even wait.
    assert result.migration_lock_wait_seconds == 0
    assert result.locks_observed.get("orders") in (None, "SHARE UPDATE EXCLUSIVE")
    assert result.error is None


def test_seed_replaces_generated_rows(tmp_path: Path) -> None:
    seed = tmp_path / "seed.sql"
    seed.write_text(
        "INSERT INTO products (sku, region) SELECT 'sku-' || g, 1 FROM generate_series(1, 50) g;",
        encoding="utf-8",
    )

    result = _probe(
        tmp_path,
        "CREATE INDEX CONCURRENTLY idx_products_region ON products (region);\n",
        seed_files=(seed,),
    )

    assert [(t.name, t.rows, t.seeded) for t in result.tables] == [("products", 50, True)]
    assert _operation(result, Operation.WRITE) == (0.0, 0)
