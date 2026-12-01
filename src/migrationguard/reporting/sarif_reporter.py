"""SARIF 2.1.0, the format GitHub code scanning and most CI dashboards import."""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any, TextIO

from migrationguard import __version__
from migrationguard.analysis.engine import AnalysisResult
from migrationguard.reporting.catalog import rule_catalog
from migrationguard.reporting.locations import file_position, full_message, posix_path
from migrationguard.rules.severity import Severity

SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"
_LEVELS = {Severity.ERROR: "error", Severity.WARNING: "warning", Severity.INFO: "note"}


def build_sarif(result: AnalysisResult) -> dict[str, Any]:
    catalog = rule_catalog()
    index = {info.id: position for position, info in enumerate(catalog)}
    rules = [
        {
            "id": info.id,
            "name": info.name,
            "shortDescription": {"text": info.summary},
            "defaultConfiguration": {"level": _LEVELS[info.severity]},
        }
        for info in catalog
    ]
    findings = sorted(result.findings, key=lambda f: (f.file, f.line, f.column, f.rule_id))
    results = []
    for finding in findings:
        line, column = file_position(finding)
        entry: dict[str, Any] = {
            "ruleId": finding.rule_id,
            "level": _LEVELS[finding.severity],
            "message": {"text": full_message(finding)},
            "locations": [
                {
                    "physicalLocation": {
                        "artifactLocation": {
                            "uri": posix_path(finding.file),
                            "uriBaseId": "%SRCROOT%",
                        },
                        "region": {"startLine": line, "startColumn": column},
                    }
                }
            ],
        }
        if finding.rule_id in index:
            entry["ruleIndex"] = index[finding.rule_id]
        properties: dict[str, Any] = {}
        if finding.sql:
            properties["sql"] = finding.sql
        if finding.risk is not None:
            properties["risk"] = asdict(finding.risk)
        if properties:
            entry["properties"] = properties
        results.append(entry)
    return {
        "$schema": SARIF_SCHEMA,
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "MigrationGuard",
                        "semanticVersion": __version__,
                        "rules": rules,
                    }
                },
                "results": results,
            }
        ],
    }


class SarifReporter:
    def __init__(self, out: TextIO) -> None:
        self._out = out

    def render(self, result: AnalysisResult) -> None:
        json.dump(build_sarif(result), self._out, indent=2)
        self._out.write("\n")
