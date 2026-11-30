"""Central list of rules; modules add themselves with ``@register``."""

from __future__ import annotations

from typing import TYPE_CHECKING

from migrationguard.rules.base import Rule

if TYPE_CHECKING:
    from migrationguard.config.models import Settings

_RULES: dict[str, type[Rule]] = {}


def register[R: type[Rule]](cls: R) -> R:
    if cls.id in _RULES:
        raise ValueError(f"Duplicate rule id {cls.id}")
    _RULES[cls.id] = cls
    return cls


def all_rules() -> list[type[Rule]]:
    # Built-in rules are already registered: importing any module of this package runs
    # migrationguard/rules/__init__.py, which imports every rule module.
    return [_RULES[rule_id] for rule_id in sorted(_RULES)]


def enabled_rules(settings: Settings) -> list[Rule]:
    return [
        cls()
        for cls in all_rules()
        if settings.is_enabled(cls.id) and settings.pg_version >= cls.min_pg_version
    ]
