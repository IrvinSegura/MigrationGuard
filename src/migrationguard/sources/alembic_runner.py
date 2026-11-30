"""Generate offline SQL for every Alembic revision. Runs inside the analyzed project's Python.

This file is executed with ``python -c`` by ``migrationguard.sources.alembic``, so it must
only use the standard library and Alembic. Each revision is generated on its own: a
revision whose Python code needs a live database fails alone instead of hiding the rest.

Every chunk Alembic writes is recorded with its offset in the output and the lines of the
revision file found on the call stack, so findings can point at the ``op.*`` call that
produced the SQL instead of at the generated SQL.

Arguments: <alembic.ini> <database url> <output json path>
"""

from __future__ import annotations

import io
import json
import os
import sys
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.ddl.impl import DefaultImpl
from alembic.operations.batch import BatchOperationsImpl
from alembic.script import ScriptDirectory

# "batch_lines": set while a batch_alter_table() block replays its queued operations.
_current: dict[str, Any] = {"path": "", "chunks": [], "batch_lines": None}
_original_output = DefaultImpl.static_output


def _normalized(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _revision_lines(frame: Any) -> list[int]:
    """Lines of the revision file on the call stack, innermost first."""
    lines = []
    while frame is not None:
        if _normalized(frame.f_code.co_filename) == _current["path"]:
            lines.append(frame.f_lineno)
        frame = frame.f_back
    return lines


def _recording_output(self: DefaultImpl, text: str) -> None:
    lines = _current["batch_lines"] or _revision_lines(sys._getframe(1))
    offset = self.output_buffer.tell() if self.output_buffer is not None else 0
    _current["chunks"].append([offset, lines])
    _original_output(self, text)


class _RecordingBatch(list[Any]):
    """The operation queue of batch_alter_table(), which only runs when the block exits.

    Each queued operation remembers the line of its ``batch.*`` call, and that line is
    reported while the operation is replayed, instead of the end of the ``with`` block.
    """

    def __init__(self) -> None:
        super().__init__()
        self.lines: list[list[int]] = []

    def append(self, item: Any) -> None:
        self.lines.append(_revision_lines(sys._getframe(1)))
        super().append(item)

    def __iter__(self) -> Any:
        try:
            # No zip(strict=...): this file also runs on the older Pythons of analyzed projects.
            for index, item in enumerate(list.__iter__(self)):
                _current["batch_lines"] = self.lines[index] if index < len(self.lines) else None
                yield item
        finally:
            _current["batch_lines"] = None


def _install_hooks() -> None:
    DefaultImpl.static_output = _recording_output  # type: ignore[method-assign]
    original_init: Any = BatchOperationsImpl.__init__

    def recording_init(self: Any, *args: Any, **kwargs: Any) -> None:
        original_init(self, *args, **kwargs)
        self.batch = _RecordingBatch()

    BatchOperationsImpl.__init__ = recording_init  # type: ignore[method-assign]


def _start_of(down_revision: str | list[str] | tuple[str, ...] | None) -> str:
    if down_revision is None:
        return "base"
    if isinstance(down_revision, str):
        return down_revision
    return down_revision[0]  # A merge: the output is split by marker later.


def main() -> None:
    ini_path, url, out_path = sys.argv[1], sys.argv[2], sys.argv[3]
    script = ScriptDirectory.from_config(Config(ini_path))
    _install_hooks()
    results = []
    for revision in reversed(list(script.walk_revisions())):
        buffer = io.StringIO()
        config = Config(ini_path, output_buffer=buffer)
        config.set_main_option("sqlalchemy.url", url)
        upgrade_range = f"{_start_of(revision.down_revision)}:{revision.revision}"
        entry: dict[str, Any] = {
            "revision": revision.revision,
            "path": revision.path,
            "range": upgrade_range,
        }
        _current["path"] = _normalized(revision.path)
        _current["chunks"] = []
        _current["batch_lines"] = None
        try:
            command.upgrade(config, upgrade_range, sql=True)
            entry["sql"] = buffer.getvalue()
            entry["chunks"] = _current["chunks"]
        except Exception as error:  # Any failure makes only this revision unanalyzable.
            entry["error"] = f"{type(error).__name__}: {error}"
        results.append(entry)
    with open(out_path, "w", encoding="utf-8") as file:
        json.dump(results, file)


if __name__ == "__main__":  # True under ``python -c``; importing this module does nothing.
    main()
