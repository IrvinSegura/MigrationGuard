"""Rule catalog. Importing this package registers every built-in rule."""

from migrationguard.rules import columns, constraints, destructive, indexes, locking

__all__ = ["columns", "constraints", "destructive", "indexes", "locking"]
