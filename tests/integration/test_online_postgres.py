"""Online mode against a real PostgreSQL in Docker: severity follows the real table size."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest
from typer.testing import CliRunner

from migrationguard.catalog.introspector import introspect
from migrationguard.cli.app import app

# CI runs a matrix of versions; locally the default image is enough.
IMAGE = os.environ.get("MIGRATIONGUARD_TEST_PG_IMAGE", "postgres:17")
SMALL, LARGE = 1_000, 50_000

MIGRATION = """\
SET lock_timeout = '5s';
CREATE INDEX idx_tiny_id ON tiny (id);
CREATE INDEX idx_medium_id ON medium (id);
CREATE INDEX idx_big_id ON big (id);
ALTER TABLE medium ALTER COLUMN note SET NOT NULL;
ALTER TABLE big ALTER COLUMN note SET NOT NULL;
ALTER TABLE big ADD COLUMN token uuid DEFAULT app_token();
"""


def _docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    probe = subprocess.run(["docker", "info"], capture_output=True, check=False)
    return probe.returncode == 0


@pytest.fixture(scope="module")
def database_url() -> Iterator[str]:
    if not _docker_available():
        pytest.skip("Docker is not available")
    psycopg = pytest.importorskip("psycopg")
    postgres = pytest.importorskip("testcontainers.community.postgres")

    with postgres.PostgresContainer(IMAGE, driver=None) as container:
        url = container.get_connection_url()
        with psycopg.connect(url, autocommit=True) as connection:
            for table, rows in (("tiny", 10), ("medium", 5_000), ("big", 60_000)):
                connection.execute(
                    f"CREATE TABLE {table} AS "
                    f"SELECT g AS id, md5(g::text) AS note FROM generate_series(1, {rows}) g"
                )
                connection.execute(f"ANALYZE {table}")
            # Unknown to the built-in list: only pg_proc says it is volatile.
            connection.execute(
                "CREATE FUNCTION app_token() RETURNS uuid VOLATILE LANGUAGE sql "
                "AS 'SELECT gen_random_uuid()'"
            )
        yield url


def _write_project(tmp_path: Path) -> Path:
    (tmp_path / "migrationguard.toml").write_text(
        f"[online]\nsmall_table_rows = {SMALL}\nlarge_table_rows = {LARGE}\n", encoding="utf-8"
    )
    migration = tmp_path / "0001_indexes.sql"
    migration.write_text(MIGRATION, encoding="utf-8")
    return migration


def _severities(output: str) -> list[tuple[str, str, str | None]]:
    report = json.loads(output)
    return [
        (f["rule_id"], f["severity"], f["risk"]["table"] if f["risk"] else None)
        for f in report["findings"]
    ]


def test_catalog_reads_sizes_and_volatility(database_url: str) -> None:
    catalog = introspect(database_url)

    big = catalog.relation("big")
    assert big is not None
    assert big.rows == 60_000
    assert big.total_bytes > 1_000_000
    assert catalog.volatility("app_token") == "v"
    assert catalog.volatility("now") == "s"
    assert catalog.major_version == int(IMAGE.split(":")[1].split("-")[0])


def test_severity_changes_with_the_real_table_size(database_url: str, tmp_path: Path) -> None:
    migration = _write_project(tmp_path)
    runner = CliRunner()

    offline = runner.invoke(app, ["check", "--format", "json", str(migration)])
    online = runner.invoke(
        app,
        ["check", "--format", "json", str(migration)],
        env={"MIGRATIONGUARD_DATABASE_URL": database_url},
    )

    assert sorted(_severities(offline.output)) == [
        ("MG001", "error", None),
        ("MG001", "error", None),
        ("MG001", "error", None),
        ("MG005", "warning", None),
        ("MG005", "warning", None),
    ]
    assert sorted(_severities(online.output)) == [
        ("MG001", "error", "public.big"),  # 60k rows >= large: stays an error.
        ("MG001", "error", "public.medium"),  # 5k rows: the rule's own severity.
        ("MG001", "info", "public.tiny"),  # 10 rows: the build takes milliseconds.
        ("MG003", "error", "public.big"),  # Found only through pg_proc.
        ("MG005", "error", "public.big"),  # A warning raised by size.
        ("MG005", "warning", "public.medium"),
    ]
    assert json.loads(online.output)["summary"]["online_server_version"] >= 130000


def test_online_text_output_shows_the_size(database_url: str, tmp_path: Path) -> None:
    migration = _write_project(tmp_path)

    result = CliRunner().invoke(
        app, ["check", "--no-color", "--database-url", database_url, str(migration)]
    )

    assert "Size: public.big: 60.0k rows" in result.output
    assert "severity raised from warning by size" in result.output
    assert "(online: table sizes from PostgreSQL" in result.output


def test_wrong_password_is_a_usage_error(database_url: str, tmp_path: Path) -> None:
    migration = _write_project(tmp_path)
    scheme, rest = database_url.split("://", 1)
    credentials, host = rest.split("@", 1)
    bad_url = f"{scheme}://{credentials.split(':')[0]}:wrong@{host}"

    result = CliRunner().invoke(app, ["check", "--database-url", bad_url, str(migration)])

    assert result.exit_code == 2
    assert "Cannot read the database catalog" in result.output
    assert ":wrong@" not in result.output  # The URL, with its password, is never echoed.
