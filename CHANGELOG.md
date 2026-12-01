# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.0] - 2026-12-01

First release.

### Added

- `migrationguard check` command for plain `.sql` files and directories.
- Parser built on pglast (the real PostgreSQL parser) with line and column per statement.
- Rules MG001 `create-index-without-concurrently`, MG003 `add-column-volatile-default`
  and MG006 `add-foreign-key-without-not-valid`.
- MG000 `parse-error` finding for SQL that PostgreSQL cannot parse.
- Text reporter grouped by file, with lock level, blocked operations and fix.
- Exit codes 0 / 1 / 2 / 3 and `--fail-on`.
- CI with ruff, mypy (strict) and pytest on Python 3.12–3.14.
- Rules MG002, MG004, MG005 and MG007 to MG015 (15 rules in total).
- Analysis context: `lock_timeout` tracking (`SET LOCAL`, `RESET`, `ROLLBACK`), locks held by
  the open transaction, and columns proven NOT NULL by a validated CHECK.
- Lock model per statement (`locks_for`), including the weaker locks of `VALIDATE CONSTRAINT`,
  foreign keys, triggers and `CONCURRENTLY` operations.
- Inline suppressions with a mandatory reason, plus MG998 `unused-suppression` and
  MG999 `invalid-suppression`.
- Alembic source: runs `alembic upgrade --sql` per revision in the project's own interpreter
  (offline, no database) and reports revisions that cannot be generated as MG997.
- Flyway source: `V__` scripts in numeric version order, then `R__`; locations from
  `flyway.conf`; `executeInTransaction=false` from `.sql.conf` files.
- Automatic source detection and `--source auto|sql|alembic|flyway`.
- Configuration in `[tool.migrationguard]` of `pyproject.toml` or in `migrationguard.toml`:
  `pg_version`, `fail_on`, `source`, `exclude`, per-rule `off`/severity, Alembic and Flyway
  options. Unknown keys and rule ids are rejected.
- JSON reporter (`--format json`) with `schema_version` 1.
- Documentation page per rule in `docs/rules/`; tests run each page's bad and good examples.
- Alembic findings point at the line of the `op.*` / `batch.*` call in the revision file that
  generated the statement, including operations queued by `batch_alter_table()`.
- `# migrationguard:ignore` comments in Alembic revisions, covering every SQL statement their
  Python statement generates.
- Output formats `sarif` (SARIF 2.1.0), `github` (workflow annotations) and `markdown`, plus
  `--report FORMAT:PATH` to write extra reports in the same run.
- Composite GitHub Action (`action.yml`) with annotations, job summary and optional SARIF
  upload; pre-commit hook (`.pre-commit-hooks.yaml`).
- Release workflow: TestPyPI, smoke test from TestPyPI, then PyPI with trusted publishing.
- Online mode (`--database-url` or `MIGRATIONGUARD_DATABASE_URL`, extra `migrationguard[online]`):
  read-only introspection of `pg_class`, `pg_stat_user_tables` and `pg_proc`.
- Risk scorer: lock weight x duration weight x size factor, an estimated lock time, and
  severities adjusted to the real table size (`[tool.migrationguard.online]` thresholds).
- Real function volatility from `pg_proc` for MG003.
- `pg_version` limited to the supported range 13-18 and taken from the server in online mode;
  version differences centralized in `analysis/pg_versions.py`.
- PostgreSQL 18: MG005 also checks `ADD CONSTRAINT ... NOT NULL` and suggests `NOT VALID` +
  `VALIDATE`; rule MG016 `add-column-stored-generated` suggests `VIRTUAL` columns.
- MG003 reports `GENERATED ... AS IDENTITY` columns added to existing tables.
- Integration tests against real PostgreSQL 13-18 with testcontainers.
- `migrationguard probe` (extra `migrationguard[probe]`): runs a migration on a throwaway
  PostgreSQL in Docker after the earlier migrations, with generated rows and concurrent
  `SELECT` / `INSERT` clients, samples `pg_stat_activity` and `pg_locks` every 50 ms and reports
  the seconds of blocked reads and writes, p99 latency before, during and after, the migration's
  own lock wait and a verdict (exit code 1 when `UNSAFE` or `FAILED`).
- Row generation from the real columns (types, enums, domains, identity, foreign keys, including
  the ones the migration adds); `--seed` for your own data, `--table-rows` per table.
- `--long-transaction` to reproduce the lock queue, `--timeline` CSV export, `--format json`.
- Flyway source: a script that only holds statements Flyway runs outside a transaction
  (`CREATE INDEX CONCURRENTLY`, `VACUUM`, ...) is no longer analyzed as transactional, which
  removes a false MG002; `mixed` from `flyway.conf` or `[tool.migrationguard.flyway]`.
- Rule MG017 `concurrently-behind-open-transaction`: in Flyway, `CREATE INDEX` / `REINDEX
  CONCURRENTLY` never end while Flyway's transactional lock is on (its default). The setting is
  read from Spring Boot's `application.properties` / `.yml`, `flyway.conf` or
  `[tool.migrationguard.flyway] transactional_lock`.
- A Flyway script given alone (`check path/V49__x.sql`) is read as part of its project, so its
  transaction, `mixed` and lock rules apply; `probe` applies the earlier migrations first.
- probe formats `markdown` (for a PR comment or CI job summary) and `html` (one self-contained
  file with the report and the latency chart), plus `--report FORMAT:PATH`. Text that comes from
  the migration (table names, database errors) is escaped in both, so a name like `x<!--` cannot
  hide the rest of a job summary or add a link.
- Before/after migrations in `examples/probe/` and `scripts/benchmarks.py`, with the results,
  the probe guide and the lock queue explained in the README.
- `py.typed` marker, so type checkers use the package's annotations.
- `python -m migrationguard` runs the CLI.
- An Alembic revision given alone (`check path/to/versions/0042_x.py`) is generated with its
  project, from the nearest `alembic.ini` above it, instead of being parsed as SQL (a false
  MG000); `probe` also gets the revisions before it. A Python file that is not a revision is a
  usage error (exit code 2).
- Technical decisions in the README (pglast, generated Alembic SQL, stateless rules,
  suppressions with a reason, read-only online mode, throwaway database for `probe`).
- Bilingual `probe` HTML report: every text, including the message and fix of each rule, in
  Spanish and English, Spanish first, switched with an ES / EN toggle made with CSS only (the
  page still runs no scripts). Other outputs stay in English.
- README demo GIF of `check` on the example Alembic project in `tests/fixtures/`, reproducible
  with `scripts/demo_gif.py`, and screenshots of `probe` HTML reports.

[Unreleased]: https://github.com/IrvinSegura/migrationguard/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/IrvinSegura/migrationguard/releases/tag/v0.1.0
