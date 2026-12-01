from __future__ import annotations

import json
from io import StringIO

from conftest import analyze_sql
from migrationguard import __version__
from migrationguard.reporting.json_reporter import SCHEMA_VERSION, JsonReporter


def _render(sql: str) -> dict[str, object]:
    out = StringIO()
    JsonReporter(out).render(analyze_sql(sql))
    data: dict[str, object] = json.loads(out.getvalue())
    return data


def test_report_shape() -> None:
    report = _render(
        '-- migrationguard:ignore MG010 reason="tiny"\n'
        "ALTER TABLE prices ADD COLUMN id uuid DEFAULT gen_random_uuid();\n"
        "CREATE INDEX i ON prices (a);"
    )

    assert report["schema_version"] == SCHEMA_VERSION
    assert report["tool"] == {"name": "migrationguard", "version": __version__}
    assert report["summary"] == {
        "migrations": 1,
        "findings": 2,
        "errors": 2,
        "warnings": 0,
        "infos": 0,
        "suppressed": 1,
        "parse_errors": 0,
        "online_server_version": None,
    }


def test_finding_fields() -> None:
    report = _render("CREATE INDEX i ON prices (a);")
    findings = report["findings"]
    assert isinstance(findings, list)

    assert findings == [
        {
            "rule_id": "MG001",
            "rule_name": "create-index-without-concurrently",
            "severity": "error",
            "message": findings[0]["message"],
            "suggestion": findings[0]["suggestion"],
            "file": "inline.sql",
            "line": 1,
            "column": 1,
            "generated_sql": False,
            "sql": "CREATE INDEX i ON prices (a)",
            "lock": "SHARE",
            "blocks": ["INSERT", "UPDATE", "DELETE"],
            "tables": ["prices"],
            "risk": None,
        }
    ]


def test_empty_report() -> None:
    report = _render("SELECT 1;")

    assert report["findings"] == []
