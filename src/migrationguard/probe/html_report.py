"""A probe as one self-contained HTML file: the report and the latency chart, no server.

Meant to be a CI artifact you download and open. Everything is inline (styles and SVG), the
page follows the light/dark preference of the viewer and every value from the migration or
the database is escaped.

The report is bilingual: every text is written once per language inside an element with a
``lang`` attribute, and a pair of radio buttons switches between them with CSS alone, so the
page still runs no scripts. Spanish is selected first.
"""

from __future__ import annotations

from collections.abc import Sequence
from html import escape

from migrationguard import __version__
from migrationguard.i18n import DEFAULT_LANGUAGE, Language, Text
from migrationguard.probe.chart import Panel, latency_svg, points_for
from migrationguard.probe.models import OperationReport, ProbeResult, QuerySample, Verdict
from migrationguard.probe.report import (
    context_text,
    format_ms,
    format_seconds,
    verdict_reason_text,
)
from migrationguard.reporting.locations import posix_path
from migrationguard.rules.severity import Severity

# The default language first: it is the one the page opens with.
_LANGUAGES = (DEFAULT_LANGUAGE, *(lang for lang in Language if lang is not DEFAULT_LANGUAGE))
_LANGUAGE_NAMES = {Language.ES: "Español", Language.EN: "English"}

_VERDICTS = {
    Verdict.SAFE: Text(en="SAFE", es="SEGURA"),
    Verdict.UNSAFE: Text(en="UNSAFE", es="INSEGURA"),
    Verdict.FAILED: Text(en="FAILED", es="FALLIDA"),
}


def _toggle_css() -> str:
    """Hide every language but the checked one, and mark the checked button."""
    rules = []
    for shown in _LANGUAGES:
        hidden = ", ".join(
            f'#mg-lang-{shown.value}:checked ~ main [lang="{other.value}"]'
            for other in _LANGUAGES
            if other is not shown
        )
        button = f'#mg-lang-{shown.value}:checked ~ main label[for="mg-lang-{shown.value}"]'
        focus = f'#mg-lang-{shown.value}:focus-visible ~ main label[for="mg-lang-{shown.value}"]'
        rules += [
            f"{hidden} {{ display: none; }}",
            f"{button} {{ background: var(--fg); color: var(--bg); }}",
            f"{focus} {{ outline: 2px solid var(--mg-bar); outline-offset: 2px; }}",
        ]
    return "\n".join(rules)


_STYLE = (
    """
:root {
  color-scheme: light dark;
  --bg: #ffffff; --fg: #1f2328; --muted: #59636e; --border: #d1d9e0; --card: #f6f8fa;
  --ok: #1a7f37; --warn: #9a6700; --danger: #cf222e;
  --mg-fg: var(--fg); --mg-muted: var(--muted); --mg-axis: #8c959f;
  --mg-shade: #fde2e1; --mg-bar: #0969da; --mg-fail: #cf222e;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0d1117; --fg: #e6edf3; --muted: #9198a1; --border: #3d444d; --card: #151b23;
    --ok: #3fb950; --warn: #d29922; --danger: #f85149;
    --mg-axis: #656c76; --mg-shade: #3d1d20; --mg-bar: #4493f8; --mg-fail: #f85149;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0; background: var(--bg); color: var(--fg);
  font: 15px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif;
}
main { max-width: 860px; margin: 0 auto; padding: 32px 16px 48px; }
h1 { font-size: 1.35rem; margin: 4px 0 12px; overflow-wrap: anywhere; }
h2 { font-size: 1.05rem; margin: 36px 0 12px; }
code { font: 0.9em ui-monospace, SFMono-Regular, Consolas, monospace; }
.topbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.eyebrow { margin: 0; color: var(--muted); font-size: 0.85rem; letter-spacing: 0.04em;
  text-transform: uppercase; }
.lang-input { position: absolute; width: 1px; height: 1px; opacity: 0; margin: 0;
  pointer-events: none; }
.lang-switch { display: inline-flex; border: 1px solid var(--border); border-radius: 999px;
  overflow: hidden; }
.lang-switch label { padding: 2px 12px; cursor: pointer; color: var(--muted);
  font-size: 0.8rem; font-weight: 700; letter-spacing: 0.04em; }
.verdict { margin: 0 0 8px; font-size: 1.05rem; }
.badge { display: inline-block; padding: 1px 10px; margin-right: 6px; border-radius: 999px;
  color: #ffffff; font-weight: 700; font-size: 0.85rem; letter-spacing: 0.04em; }
.safe .badge { background: var(--ok); }
.unsafe .badge, .failed .badge { background: var(--danger); }
.muted, figcaption, footer { color: var(--muted); }
.stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
  gap: 12px; margin-top: 24px; }
.stat { background: var(--card); border: 1px solid var(--border); border-radius: 10px;
  padding: 12px 14px; }
.stat .label { color: var(--muted); font-size: 0.85rem; }
.stat .value { font-size: 1.6rem; font-weight: 700; font-variant-numeric: tabular-nums; }
.stat.ok .value { color: var(--ok); }
.stat.warn .value { color: var(--warn); }
.stat.danger .value { color: var(--danger); }
figure { margin: 0; }
figure svg { width: 100%; height: auto; display: block; }
.scroll { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
th, td { text-align: left; padding: 7px 10px; border-bottom: 1px solid var(--border);
  vertical-align: top; }
th { color: var(--muted); font-weight: 600; font-size: 0.85rem; }
td.num, th.num { text-align: right; white-space: nowrap; }
td.sql code { white-space: pre-wrap; overflow-wrap: anywhere; }
.failed-cell { color: var(--danger); }
blockquote { margin: 16px 0; padding: 8px 14px; border-left: 3px solid var(--warn);
  background: var(--card); }
ul { padding-left: 20px; }
footer { margin-top: 40px; font-size: 0.85rem; }
"""
    + _toggle_css()
    + "\n"
)


def _text(text: Text) -> str:
    """``text`` escaped, once per language."""
    return _raw_html(Text(en=escape(text.en), es=escape(text.es)))


def _raw_html(html: Text) -> str:
    """Already-escaped HTML, once per language."""
    return "".join(f'<span lang="{lang.value}">{html.get(lang)}</span>' for lang in _LANGUAGES)


def _blocked_class(result: ProbeResult, seconds: float) -> str:
    if seconds > result.max_blocked_seconds:
        return "danger"
    return "warn" if seconds > 0 else "ok"


def _stat(label: Text, value: str, tone: str = "") -> str:
    return (
        f'<div class="stat {tone}"><div class="label">{_text(label)}</div>'
        f'<div class="value">{escape(value)}</div></div>'
    )


def _stats(result: ProbeResult) -> str:
    cards = [
        _stat(
            Text(
                en=f"{op.operation.noun_text.en} blocked",
                es=f"{op.operation.noun_text.es} bloqueadas",
            ),
            format_seconds(op.blocked_seconds),
            _blocked_class(result, op.blocked_seconds),
        )
        for op in result.operations
    ]
    cards.append(
        _stat(
            Text(en="Migration time", es="Tiempo de la migración"),
            format_seconds(result.migration_seconds),
        )
    )
    wait = result.migration_lock_wait_seconds
    cards.append(
        _stat(
            Text(en="Migration lock wait", es="Espera de locks de la migración"),
            format_seconds(wait),
            "warn" if wait > 0 else "",
        )
    )
    return f'<section class="stats">{"".join(cards)}</section>'


def _chart(result: ProbeResult, queries: Sequence[QuerySample]) -> str:
    if not result.statements:
        return ""
    origin = result.statements[0].start
    panels = []
    for op in result.operations:
        tables = ", ".join(op.tables)
        title = Text(
            en=f"{op.operation.value} latency on {tables}",
            es=f"Latencia de {op.operation.value} en {tables}",
        )
        panels.append(
            Panel(title, points_for(queries, op.operation, origin), result.migration_seconds)
        )
    svg = latency_svg(panels, shared_scale=False, background=False, languages=_LANGUAGES)
    if not svg:
        return ""
    caption = Text(
        en=(
            "Each bar is one query, drawn from its start to its end at the height of its "
            "latency. Time 0 is the start of the migration; the shaded band is the migration "
            "running. Red bars are queries that failed."
        ),
        es=(
            "Cada barra es una consulta, dibujada de su inicio a su fin a la altura de su "
            "latencia. El tiempo 0 es el inicio de la migración; la franja sombreada es la "
            "migración corriendo. Las barras rojas son consultas que fallaron."
        ),
    )
    heading = Text(en="Latency during the migration", es="Latencia durante la migración")
    return (
        f"<h2>{_text(heading)}</h2><figure>{svg}<figcaption>{_text(caption)}</figcaption></figure>"
    )


def _errors(operation: OperationReport) -> int:
    return operation.before.errors + operation.during.errors + operation.after.errors


def _header(cells: Sequence[tuple[Text, str]]) -> str:
    return "".join(
        f'<th class="{css}">{_text(label)}</th>' if css else f"<th>{_text(label)}</th>"
        for label, css in cells
    )


def _load_row(op: OperationReport) -> str:
    operation = f"<code>{escape(op.operation.value)}</code>"
    tables = escape(", ".join(op.tables))
    noun = op.operation.noun_text
    queries = Text(
        en=f"{escape(noun.en)} {operation} on {tables}",
        es=f"{escape(noun.es)} {operation} en {tables}",
    )
    row = (
        f"<tr><td>{_raw_html(queries)}</td>"
        f'<td class="num">{escape(format_seconds(op.blocked_seconds))}</td>'
        f'<td class="num">{op.blocked_queries:,}</td>'
        f'<td class="num">{escape(format_ms(op.before.p99_ms))}</td>'
        f'<td class="num">{escape(format_ms(op.during.p99_ms))}</td>'
        f'<td class="num">{escape(format_ms(op.after.p99_ms))}</td>'
        f'<td class="num">{_errors(op):,}</td></tr>'
    )
    if op.first_error:
        label = _text(Text(en="First error:", es="Primer error:"))
        row += f'<tr><td colspan="7" class="muted">{label} {escape(op.first_error)}</td></tr>'
    return row


def _load(result: ProbeResult) -> str:
    if not result.operations:
        return ""
    header = _header(
        [
            (Text(en="Queries", es="Consultas"), ""),
            (Text(en="Blocked", es="Bloqueado"), "num"),
            (Text(en="Waited", es="Esperaron"), "num"),
            (Text(en="p99 before", es="p99 antes"), "num"),
            (Text(en="p99 during", es="p99 durante"), "num"),
            (Text(en="p99 after", es="p99 después"), "num"),
            (Text(en="Errors", es="Errores"), "num"),
        ]
    )
    rows = "".join(_load_row(op) for op in result.operations)
    return (
        f"<h2>{_text(Text(en='Load', es='Carga'))}</h2>"
        f'<div class="scroll"><table><thead><tr>{header}</tr></thead>'
        f"<tbody>{rows}</tbody></table></div>"
    )


def _migration(result: ProbeResult) -> str:
    statements = [s for s in result.statements if s.line is not None or s.error is not None]
    parts = [f"<h2>{_text(Text(en='Migration', es='Migración'))}</h2>"]
    if statements:
        header = _header(
            [
                (Text(en="Line", es="Línea"), "num"),
                (Text(en="Statement", es="Sentencia"), ""),
                (Text(en="Time", es="Tiempo"), "num"),
                (Text(en="Expected lock", es="Lock esperado"), ""),
            ]
        )
        rows = "".join(
            f'<tr><td class="num">{s.line or "-"}</td>'
            f'<td class="sql"><code>{escape(" ".join(s.sql.split()))}</code>'
            + (f'<div class="failed-cell">{escape(s.error)}</div>' if s.error else "")
            + f'</td><td class="num">{escape(format_seconds(s.seconds))}</td>'
            f"<td>{escape(s.lock or '-')}</td></tr>"
            for s in statements
        )
        parts.append(
            f'<div class="scroll"><table><thead><tr>{header}</tr></thead>'
            f"<tbody>{rows}</tbody></table></div>"
        )
    if result.migration_lock_wait_seconds > 0:
        wait = format_seconds(result.migration_lock_wait_seconds)
        waited = Text(
            en=f"The migration waited {wait} for its locks, and every conflicting query "
            "queued behind it.",
            es=f"La migración esperó {wait} por sus locks, y cada consulta en conflicto se "
            "formó detrás de ella.",
        )
        parts.append(f"<blockquote>{_text(waited)}</blockquote>")
    if result.locks_observed:
        held = Text(
            en=", ".join(
                f"{escape(mode)} on <code>{escape(table)}</code>"
                for table, mode in result.locks_observed.items()
            ),
            es=", ".join(
                f"{escape(mode)} en <code>{escape(table)}</code>"
                for table, mode in result.locks_observed.items()
            ),
        )
        seen = Text(en=f"Locks seen: {held.en}.", es=f"Locks observados: {held.es}.")
        parts.append(f"<p>{_raw_html(seen)}</p>")
    return "".join(parts)


def _findings(result: ProbeResult) -> str:
    findings = [f for f in result.findings if f.severity is not Severity.INFO]
    if not findings:
        return ""
    items = "".join(
        f"<li><strong>{escape(f.rule_id)}</strong> "
        + _raw_html(
            Text(
                en=f"line {f.line}: {escape(f.message)} "
                f'<span class="muted">Fix: {escape(f.suggestion)}</span>',
                es=f"línea {f.line}: {escape(f.message_es)} "
                f'<span class="muted">Corrección: {escape(f.suggestion_es)}</span>',
            )
        )
        + "</li>"
        for f in findings
    )
    heading = Text(
        en="Static analysis of the same migration",
        es="Análisis estático de la misma migración",
    )
    return f"<h2>{_text(heading)}</h2><ul>{items}</ul>"


def _notes(result: ProbeResult) -> str:
    return "".join(
        '<p class="muted">'
        + _raw_html(Text(en=f"Note: {escape(note.en)}", es=f"Nota: {escape(note.es)}"))
        + "</p>"
        for note in result.notes
    )


def _language_switch() -> str:
    """The radio buttons go before ``main`` so the CSS can reach everything after them."""
    inputs = "".join(
        f'<input type="radio" name="mg-lang" id="mg-lang-{lang.value}" class="lang-input"'
        f"{' checked' if lang is DEFAULT_LANGUAGE else ''} "
        f'aria-label="{_LANGUAGE_NAMES[lang]}">'
        for lang in _LANGUAGES
    )
    return f"{inputs}\n"


def _language_buttons() -> str:
    labels = "".join(
        f'<label for="mg-lang-{lang.value}" title="{_LANGUAGE_NAMES[lang]}">'
        f"{lang.value.upper()}</label>"
        for lang in _LANGUAGES
    )
    return f'<div class="lang-switch" role="group" aria-label="Idioma / Language">{labels}</div>'


def build_probe_html(result: ProbeResult, queries: Sequence[QuerySample] = ()) -> str:
    verdict = result.verdict
    badge = _VERDICTS[verdict]
    file = posix_path(result.migration_file)
    footer = Text(
        en=f"Generated by MigrationGuard {__version__} on a throwaway PostgreSQL in Docker; "
        "no real database was touched.",
        es=f"Generado por MigrationGuard {__version__} en un PostgreSQL desechable en Docker; "
        "no se tocó ninguna base de datos real.",
    )
    body = (
        f'<div class="topbar"><p class="eyebrow">MigrationGuard probe</p>'
        f"{_language_buttons()}</div>"
        f"<h1><code>{escape(file)}</code></h1>"
        f'<p class="verdict {verdict.value}"><span class="badge">{_text(badge)}</span>'
        f"{_text(verdict_reason_text(result))}</p>"
        f'<p class="muted">{_text(context_text(result))}</p>'
        f"{_stats(result)}{_chart(result, queries)}{_load(result)}{_migration(result)}"
        f"{_findings(result)}{_notes(result)}"
        f"<footer>{_text(footer)}</footer>"
    )
    return (
        f'<!doctype html>\n<html lang="{DEFAULT_LANGUAGE.value}">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{escape(badge.get(DEFAULT_LANGUAGE))}: {escape(file)}</title>\n"
        f"<style>{_STYLE}</style>\n</head>\n<body>\n{_language_switch()}"
        f"<main>{body}</main>\n</body>\n</html>\n"
    )
