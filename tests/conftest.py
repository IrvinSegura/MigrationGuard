from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from migrationguard.analysis.engine import AnalysisResult, analyze
from migrationguard.catalog.models import Catalog
from migrationguard.config.models import Settings
from migrationguard.i18n import Text
from migrationguard.rules.registry import enabled_rules
from migrationguard.sources.base import MigrationUnit

FIXTURES = Path(__file__).parent / "fixtures"

# A fixture can pin the PostgreSQL version it is about: "-- pg-version: 18".
_PG_VERSION_HEADER = re.compile(r"^--\s*pg-version:\s*(?P<version>\d+)\s*$", re.M)
# Or a transaction the migration tool keeps open while it runs: "-- open-transaction: Flyway".
_OPEN_TRANSACTION_HEADER = re.compile(r"^--\s*open-transaction:\s*(?P<holder>.+?)\s*$", re.M)


def analyze_sql(
    sql: str,
    *,
    transactional: bool = False,
    catalog: Catalog | None = None,
    open_transaction_holder: Text | None = None,
    **settings: Any,
) -> AnalysisResult:
    """Run every built-in rule over an in-memory SQL string."""
    header = _PG_VERSION_HEADER.search(sql)
    if header and "pg_version" not in settings:
        settings["pg_version"] = int(header.group("version"))
    holder = _OPEN_TRANSACTION_HEADER.search(sql)
    if holder and open_transaction_holder is None:
        open_transaction_holder = Text(en=holder.group("holder"), es=holder.group("holder"))
    validated = Settings.model_validate(settings)
    unit = MigrationUnit(
        id="inline",
        source_file=Path("inline.sql"),
        sql=sql,
        transactional=transactional,
        open_transaction_holder=open_transaction_holder,
    )
    return analyze([unit], enabled_rules(validated), validated, catalog)


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES
