"""Output formats of a probe and the ``--report FORMAT:PATH`` files."""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path
from typing import TextIO

from rich.console import Console

from migrationguard.probe.html_report import build_probe_html
from migrationguard.probe.markdown_report import build_probe_markdown
from migrationguard.probe.models import ProbeError, ProbeResult, QuerySample
from migrationguard.probe.report import ProbeTextReporter, build_probe_report


class ProbeFormat(StrEnum):
    TEXT = "text"
    JSON = "json"
    MARKDOWN = "markdown"
    HTML = "html"


def parse_report_spec(spec: str) -> tuple[ProbeFormat, Path]:
    """``html:probe.html`` -> (HTML, path). Splits on the first colon only."""
    name, separator, path = spec.partition(":")
    formats = ", ".join(f.value for f in ProbeFormat)
    if not separator or not path:
        raise ProbeError(f"--report expects FORMAT:PATH, got {spec!r} (formats: {formats})")
    try:
        return ProbeFormat(name.strip().lower()), Path(path)
    except ValueError as error:
        raise ProbeError(f"Unknown report format {name!r} (formats: {formats})") from error


def render_probe(
    output_format: ProbeFormat,
    result: ProbeResult,
    out: TextIO,
    *,
    color: bool,
    queries: Sequence[QuerySample] = (),
) -> None:
    """Write ``result`` to ``out``; ``queries`` feed the latency chart of the HTML report."""
    match output_format:
        case ProbeFormat.TEXT:
            console = Console(file=out, no_color=not color, highlight=False, soft_wrap=True)
            ProbeTextReporter(console).render(result)
        case ProbeFormat.JSON:
            out.write(build_probe_report(result).model_dump_json(indent=2))
            out.write("\n")
        case ProbeFormat.MARKDOWN:
            out.write(build_probe_markdown(result))
        case ProbeFormat.HTML:
            out.write(build_probe_html(result, queries))


def write_probe_report(
    output_format: ProbeFormat,
    result: ProbeResult,
    path: Path,
    queries: Sequence[QuerySample] = (),
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as file:
        render_probe(output_format, result, file, color=False, queries=queries)
