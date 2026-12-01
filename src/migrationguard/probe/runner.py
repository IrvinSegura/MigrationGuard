"""Orchestrate a probe: database, schema, data, load, migration, measurements."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence
from contextlib import ExitStack, suppress
from dataclasses import dataclass

from migrationguard.analysis.engine import analyze
from migrationguard.config.models import Settings
from migrationguard.i18n import Text
from migrationguard.probe.container import (
    Connection,
    connect,
    postgres_container,
    psycopg_module,
)
from migrationguard.probe.datagen import (
    LOAD_CHUNK_ROWS,
    LOAD_INDEX_BASE,
    PARENT_ROWS_CAP,
    Generator,
    TableShape,
    add_foreign_key,
    existing_rows_insert,
    quote_ident,
    read_shapes,
    resolve_table,
)
from migrationguard.probe.load import CLIENT_INDEX_STRIDE, LoadClient
from migrationguard.probe.models import (
    LoadedTable,
    Operation,
    ProbeError,
    ProbeOptions,
    ProbeResult,
    QuerySample,
    StatementRun,
)
from migrationguard.probe.monitor import LockMonitor
from migrationguard.probe.plan import (
    ProbePlan,
    ScriptStatement,
    locked_tables,
    planned_foreign_keys,
    script,
    setup_unit,
)
from migrationguard.probe.stats import migration_wait_seconds, operation_report, strongest_locks
from migrationguard.rules.registry import enabled_rules
from migrationguard.sources.base import MigrationUnit
from migrationguard.sources.paths import display_path

Progress = Callable[[str], None]

_JOIN_SECONDS = 10.0


def _first_line(error: BaseException) -> str:
    text = str(error).strip()
    return text.splitlines()[0] if text else type(error).__name__


def _rollback_if_needed(connection: Connection) -> None:
    """Leave an aborted transaction so its locks are released (statement errors in BEGIN)."""
    if connection.info.transaction_status != 0:  # 0 is IDLE: not in a transaction.
        with suppress(Exception):  # The connection may be gone.
            connection.execute("ROLLBACK")


def run_setup(connection: Connection, unit: MigrationUnit) -> None:
    """Apply an earlier migration, a --setup or a --seed file; errors stop the probe."""
    for statement in script(unit):
        try:
            connection.execute(statement.sql)
        except Exception as error:
            _rollback_if_needed(connection)
            where = f"{unit.source_file}:{statement.line}" if statement.line else unit.id
            raise ProbeError(f"setup failed at {where}: {_first_line(error)}") from error


def run_migration(
    connection: Connection, statements: Sequence[ScriptStatement]
) -> tuple[list[StatementRun], str | None]:
    """Run the statements one by one, timing each; stop at the first error."""
    runs: list[StatementRun] = []
    for statement in statements:
        start = time.perf_counter()
        try:
            connection.execute(statement.sql)
        except Exception as error:  # A failing migration is a probe result.
            end = time.perf_counter()
            message = _first_line(error)
            runs.append(
                StatementRun(
                    statement.sql, statement.line, start, end, statement.lock_label, message
                )
            )
            _rollback_if_needed(connection)
            return runs, message
        runs.append(
            StatementRun(
                statement.sql, statement.line, start, time.perf_counter(), statement.lock_label
            )
        )
    return runs, None


@dataclass
class _Data:
    tables: list[LoadedTable]
    inserts: dict[str, str]  # Locked table -> INSERT of one row for its write clients.
    notes: list[Text]


def _row_counts(
    connection: Connection, locked: list[str], shapes: dict[str, TableShape], options: ProbeOptions
) -> dict[str, int]:
    overrides: dict[str, int] = {}
    with connection.cursor() as cursor:
        for name, rows in options.table_rows.items():
            resolved = resolve_table(cursor, name)
            if resolved is None:
                raise ProbeError(f"--table-rows: table {name!r} does not exist after the setup")
            overrides[resolved] = rows
    counts: dict[str, int] = {}
    for table in shapes:
        default = options.rows if table in locked else min(options.rows, PARENT_ROWS_CAP)
        counts[table] = overrides.get(table, default)
    return counts


def _generate(
    connection: Connection,
    locked: list[str],
    shapes: dict[str, TableShape],
    options: ProbeOptions,
    progress: Progress,
) -> _Data:
    counts = _row_counts(connection, locked, shapes, options)
    generator = Generator(shapes, counts)
    for table in shapes:
        generator.columns(table)  # A column without a generator fails before any load.
    # Values are consistent by construction; replica mode skips FK and trigger checks so
    # the tables load in any order, much faster.
    connection.execute("SET session_replication_role = replica")
    try:
        for table, rows in counts.items():
            if rows <= 0:
                continue
            progress(f"Loading {rows:,} rows into {table}")
            for first in range(1, rows + 1, LOAD_CHUNK_ROWS):
                last = min(first + LOAD_CHUNK_ROWS - 1, rows)
                try:
                    connection.execute(generator.insert_series(table, first, last))
                except Exception as error:
                    raise ProbeError(
                        f"cannot generate rows for {table}: {_first_line(error)}; "
                        "load the data yourself with --seed"
                    ) from error
    finally:
        connection.execute("SET session_replication_role = DEFAULT")
    # Inserts through the sequence (the migration's own, for example) must not collide.
    for table, shape in shapes.items():
        for column, sequence in shape.sequences:
            _advance_sequence(connection, table, column, sequence)
    return _Data(
        tables=[
            LoadedTable(table, counts[table], referenced=table not in locked) for table in shapes
        ],
        inserts={table: generator.insert_one(table) for table in locked},
        notes=[],
    )


def _advance_sequence(connection: Connection, table: str, column: str, sequence: str) -> None:
    connection.execute(
        f"SELECT setval(%s::regclass, "
        f"greatest((SELECT max({quote_ident(column)}) FROM {table}), 1)::bigint)",
        (sequence,),
    )


def _seed(
    connection: Connection,
    locked: list[str],
    shapes: dict[str, TableShape],
    options: ProbeOptions,
    progress: Progress,
) -> _Data:
    for path in options.seed_files:
        progress(f"Running seed {path}")
        run_setup(connection, setup_unit(path))
    tables: list[LoadedTable] = []
    for table in shapes:
        row = connection.execute(f"SELECT count(*) FROM {table}").fetchone()
        tables.append(
            LoadedTable(table, int(row[0]) if row else 0, table not in locked, seeded=True)
        )
    inserts: dict[str, str] = {}
    notes: list[Text] = []
    for table in locked:
        try:
            inserts[table] = existing_rows_insert(shapes[table], shapes)
        except ProbeError as error:
            notes.append(
                Text(
                    en=f"no INSERT clients on {table}: {error}",
                    es=f"sin clientes INSERT sobre {table}: {error}",
                )
            )
    return _Data(tables, inserts, notes)


class _LongTransaction(threading.Thread):
    """A read transaction that holds ACCESS SHARE on the tables, like a slow report query."""

    def __init__(self, url: str, tables: Sequence[str], seconds: float) -> None:
        super().__init__(name="probe-long-transaction", daemon=True)
        self._connection = connect(url, "long-transaction")
        self._seconds = seconds
        self._done = threading.Event()
        self._connection.execute("BEGIN")
        for table in tables:
            self._connection.execute(f"SELECT 1 FROM {table} LIMIT 1")

    def run(self) -> None:
        self._done.wait(self._seconds)
        with self._connection as connection:
            connection.execute("COMMIT")

    def finish(self) -> None:
        self._done.set()


@dataclass
class _Run:
    statements: list[StatementRun]
    error: str | None
    window: tuple[float, float]


def _measure(
    url: str,
    statements: Sequence[ScriptStatement],
    *,
    clients: list[LoadClient],
    stop: threading.Event,
    locked: list[str],
    options: ProbeOptions,
    progress: Progress,
) -> tuple[_Run, LockMonitor]:
    migration = connect(url, "migration")
    monitor = LockMonitor(url, migration.info.backend_pid, options.sample_interval_seconds)
    with ExitStack() as cleanup:
        cleanup.enter_context(migration)
        monitor.start()
        cleanup.callback(monitor.join, _JOIN_SECONDS)
        cleanup.callback(monitor.stop)
        for client in clients:
            client.start()
        progress(f"Warming up for {options.warmup_seconds:g} s with {len(clients)} clients")
        time.sleep(options.warmup_seconds)

        long_transaction: _LongTransaction | None = None
        if options.long_transaction_seconds > 0:
            progress(f"Holding a read transaction for {options.long_transaction_seconds:g} s")
            long_transaction = _LongTransaction(url, locked, options.long_transaction_seconds)
            long_transaction.start()

        canceller = connect(url, "watchdog")
        cleanup.enter_context(canceller)
        watchdog = threading.Timer(
            options.timeout_seconds,
            lambda: canceller.execute(
                "SELECT pg_cancel_backend(%s)", (migration.info.backend_pid,)
            ),
        )
        progress("Running the migration")
        watchdog.start()
        started = time.perf_counter()
        runs, error = run_migration(migration, statements)
        ended = time.perf_counter()
        watchdog.cancel()
        if error is not None and ended - started >= options.timeout_seconds:
            error = f"cancelled after the {options.timeout_seconds:g} s timeout ({error})"

        progress(f"Cooling down for {options.cooldown_seconds:g} s")
        time.sleep(options.cooldown_seconds)
        stop.set()
        for client in clients:
            client.join(_JOIN_SECONDS)
            if client.is_alive():
                client.cancel()
                client.join(_JOIN_SECONDS)
        if long_transaction is not None:
            long_transaction.finish()
            long_transaction.join(_JOIN_SECONDS)
    return _Run(runs, error, (started, ended)), monitor


def run_probe(
    plan: ProbePlan, settings: Settings, options: ProbeOptions, progress: Progress
) -> tuple[ProbeResult, list[QuerySample]]:
    """Probe ``plan.target``; also returns every load query for the --timeline export."""
    statements = script(plan.target)  # Parse errors surface before Docker starts.
    for unit in plan.setup:
        script(unit)
    findings = analyze([plan.target], enabled_rules(settings), settings).findings
    candidates = locked_tables(plan.target)

    progress(f"Starting {options.image}")
    database_error = psycopg_module().Error
    try:
        with postgres_container(options.image) as url, connect(url, "setup") as admin:
            row = admin.execute("SHOW server_version").fetchone()
            server_version = str(row[0]) if row else "?"
            for unit in plan.setup:
                progress(f"Applying {unit.source_file}")
                run_setup(admin, unit)

            with admin.cursor() as cursor:
                resolved = [resolve_table(cursor, name) for name in candidates]
                locked = list(dict.fromkeys(table for table in resolved if table is not None))
                if not locked:
                    raise ProbeError(
                        "the migration locks no table that exists before it runs, so there is "
                        "nothing to measure (are earlier migrations or --setup missing?)"
                    )
                shapes = read_shapes(cursor, locked)
                for planned in planned_foreign_keys(plan.target):
                    child = resolve_table(cursor, planned.table)
                    parent = resolve_table(cursor, planned.parent)
                    if child is not None and parent is not None:
                        add_foreign_key(
                            cursor,
                            shapes,
                            child,
                            columns=planned.columns,
                            parent=parent,
                            parent_columns=planned.parent_columns,
                        )

            data = (
                _seed(admin, locked, shapes, options, progress)
                if options.seed_files
                else _generate(admin, locked, shapes, options, progress)
            )
            for table in shapes:
                admin.execute(f"VACUUM ANALYZE {table}")
            # Flush the load now, so the checkpoint it causes does not land in the measurement.
            admin.execute("CHECKPOINT")

            clients: list[LoadClient] = []
            stop = threading.Event()
            for table in locked:
                read = f"SELECT 1 FROM {table} LIMIT 1"
                for _ in range(options.clients):
                    clients.append(
                        LoadClient(url, Operation.READ, table, read, first_index=0, stop=stop)
                    )
                    if table in data.inserts:
                        first = LOAD_INDEX_BASE + len(clients) * CLIENT_INDEX_STRIDE
                        clients.append(
                            LoadClient(
                                url,
                                Operation.WRITE,
                                table,
                                data.inserts[table],
                                first_index=first,
                                stop=stop,
                            )
                        )
            run, monitor = _measure(
                url,
                statements,
                clients=clients,
                stop=stop,
                locked=locked,
                options=options,
                progress=progress,
            )

    except database_error as error:  # Lost connection, server crash, out of disk...
        raise ProbeError(f"database error: {_first_line(error)}") from error

    queries = [sample for client in clients for sample in client.samples]
    interval = options.sample_interval_seconds
    operations = tuple(
        operation_report(
            operation,
            locked,
            queries=queries,
            monitor=monitor.samples,
            window=run.window,
        )
        for operation in Operation
        if any(c.operation is operation for c in clients)
    )
    notes = list(data.notes)
    if monitor.error is not None:
        notes.append(
            Text(
                en=f"lock monitor stopped early: {monitor.error}",
                es=f"el monitor de locks se detuvo antes de tiempo: {monitor.error}",
            )
        )
    result = ProbeResult(
        migration_id=plan.target.id,
        migration_file=display_path(plan.target.source_file).as_posix(),
        image=options.image,
        server_version=server_version,
        tables=tuple(data.tables),
        clients=len(clients),
        warmup_seconds=options.warmup_seconds,
        statements=tuple(run.statements),
        operations=operations,
        migration_lock_wait_seconds=migration_wait_seconds(monitor.samples, run.window, interval),
        locks_observed=strongest_locks(monitor.samples, shapes),
        long_transaction_seconds=options.long_transaction_seconds,
        max_blocked_seconds=options.max_blocked_seconds,
        findings=tuple(findings),
        error=run.error,
        notes=tuple(notes),
    )
    return result, queries
