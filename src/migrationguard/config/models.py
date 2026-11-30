"""Validated settings shared by the CLI, the sources, the engine and the rule registry."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from migrationguard.analysis.pg_versions import MAX_SUPPORTED_VERSION, MIN_SUPPORTED_VERSION
from migrationguard.rules.severity import Severity

DEFAULT_PG_VERSION = 17

# "on" keeps the rule's default severity; a severity name also overrides it.
RuleSetting = Literal["on", "off", "info", "warning", "error"]


class SourceKind(StrEnum):
    AUTO = "auto"
    SQL = "sql"
    ALEMBIC = "alembic"
    FLYWAY = "flyway"


class _Section(BaseModel):
    # Unknown keys are almost always typos; fail loudly instead of ignoring them.
    model_config = ConfigDict(frozen=True, extra="forbid")


class AlembicSettings(_Section):
    python: str | None = Field(
        default=None,
        description="Interpreter of the project's environment; defaults to .venv, then this one.",
    )
    database_url: str = Field(
        default="postgresql://",
        description="Only the dialect matters: offline mode never connects.",
    )


class FlywaySettings(_Section):
    locations: list[str] = Field(
        default_factory=list,
        description="Directories with V__/R__ scripts; read from flyway.conf when empty.",
    )
    mixed: bool | None = Field(
        default=None,
        description="Flyway's mixed (spring.flyway.mixed); read from flyway.conf when unset.",
    )
    transactional_lock: bool | None = Field(
        default=None,
        description="Flyway's postgresql.transactional.lock; read from the Spring Boot or "
        "Flyway config when unset, else Flyway's default (on).",
    )


class OnlineSettings(_Section):
    """Thresholds of online mode. The database URL is never read from a file (a secret)."""

    small_table_rows: int = Field(
        default=10_000, ge=0, description="Below this many rows, size-dependent findings are info."
    )
    large_table_rows: int = Field(
        default=1_000_000, ge=1, description="From this many rows on, they are errors."
    )
    rewrite_throughput_mb_s: float = Field(
        default=100, gt=0, description="Disk throughput used to estimate how long a lock lasts."
    )

    @model_validator(mode="after")
    def _ordered_thresholds(self) -> OnlineSettings:
        if self.small_table_rows >= self.large_table_rows:
            raise ValueError("small_table_rows must be lower than large_table_rows")
        return self


class Settings(_Section):
    pg_version: int = Field(
        default=DEFAULT_PG_VERSION, ge=MIN_SUPPORTED_VERSION, le=MAX_SUPPORTED_VERSION
    )
    fail_on: Severity = Severity.ERROR
    source: SourceKind = SourceKind.AUTO
    exclude: list[str] = Field(default_factory=list)
    rules: dict[str, RuleSetting] = Field(default_factory=dict)
    alembic: AlembicSettings = Field(default_factory=AlembicSettings)
    flyway: FlywaySettings = Field(default_factory=FlywaySettings)
    online: OnlineSettings = Field(default_factory=OnlineSettings)

    @field_validator("rules")
    @classmethod
    def _known_rule_ids(cls, rules: dict[str, RuleSetting]) -> dict[str, RuleSetting]:
        from migrationguard.rules.registry import all_rules  # noqa: PLC0415 - avoids a cycle

        known = {rule.id for rule in all_rules()}
        normalized = {rule_id.upper(): value for rule_id, value in rules.items()}
        unknown = sorted(set(normalized) - known)
        if unknown:
            raise ValueError(f"unknown rule id(s): {', '.join(unknown)}")
        return normalized

    def is_enabled(self, rule_id: str) -> bool:
        return self.rules.get(rule_id, "on") != "off"

    def severity_override(self, rule_id: str) -> Severity | None:
        value = self.rules.get(rule_id, "on")
        return None if value in ("on", "off") else Severity(value)
