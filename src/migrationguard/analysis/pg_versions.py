"""PostgreSQL behaviors that depend on the major version, in one place.

Rules ask ``supports(ctx.pg_version, FEATURE)`` instead of comparing numbers themselves, so
every version difference MigrationGuard knows about is listed here.
"""

from __future__ import annotations

# Versions MigrationGuard models; older ones are out of support upstream.
MIN_SUPPORTED_VERSION = 13
MAX_SUPPORTED_VERSION = 18

# REINDEX ... CONCURRENTLY.
REINDEX_CONCURRENTLY = 12
# SET NOT NULL skips the scan when a validated CHECK (col IS NOT NULL) exists.
NOT_NULL_FROM_VALIDATED_CHECK = 12
# ADD CONSTRAINT ... NOT NULL col NOT VALID, then VALIDATE CONSTRAINT.
NOT_NULL_NOT_VALID = 18
# GENERATED ALWAYS AS (...) VIRTUAL: computed on read, no table rewrite.
VIRTUAL_GENERATED_COLUMNS = 18


def supports(pg_version: int, feature: int) -> bool:
    """True when ``pg_version`` has the behavior introduced in version ``feature``."""
    return pg_version >= feature
