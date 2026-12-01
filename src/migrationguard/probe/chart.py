"""Latency over time as an SVG chart, with no dependencies.

Each query is drawn as a bar from its start to its end at the height of its latency, so a
query that waited for the migration spans the shaded migration window instead of being a
single dot at its start. Colors are CSS variables with fallbacks: the chart works as a
standalone ``.svg`` file and follows the light/dark theme of the HTML report it is inlined in.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from html import escape

from migrationguard.i18n import Language, Text
from migrationguard.probe.models import Operation, QuerySample

_WIDTH, _PANEL_HEIGHT, _LEFT, _RIGHT, _TOP, _GAP = 760, 150, 70, 20, 30, 46
_SHADED = Text(en="shaded: migration running", es="sombreado: la migración corriendo")
_ARIA_LABEL = Text(en="Query latency over time", es="Latencia de las consultas en el tiempo")


@dataclass(frozen=True)
class Point:
    start_s: float  # Seconds from the start of the migration.
    latency_ms: float
    failed: bool = False


@dataclass(frozen=True)
class Panel:
    title: str | Text
    points: Sequence[Point]
    migration_seconds: float


def _label(value: str | Text, languages: Sequence[Language]) -> str:
    """Escaped SVG text: plain for one language, one ``<tspan lang>`` per language otherwise.

    The HTML report shows the ``tspan`` of the selected language and hides the rest.
    """
    if isinstance(value, str):
        return escape(value)
    if len(languages) == 1:
        return escape(value.get(languages[0]))
    return "".join(
        f'<tspan lang="{language.value}">{escape(value.get(language))}</tspan>'
        for language in languages
    )


def points_for(queries: Iterable[QuerySample], operation: Operation, origin: float) -> list[Point]:
    """The queries of ``operation`` as points, with times relative to ``origin``."""
    return [
        Point(q.start - origin, q.latency_ms, q.error is not None)
        for q in queries
        if q.operation is operation
    ]


def _color(name: str, fallback: str) -> str:
    return f"var(--mg-{name}, {fallback})"


def _step(span: float) -> float:
    """A round tick step that gives at most about 10 ticks over ``span``."""
    for step in (0.5, 1, 2, 5, 10, 20, 30, 60, 120, 300, 600):
        if span / step <= 10:
            return step
    return span / 10


def latency_svg(
    panels: Sequence[Panel],
    *,
    shared_scale: bool = True,
    background: bool = True,
    languages: Sequence[Language] = (Language.EN,),
) -> str:
    """One panel per series, stacked, with the same time axis.

    ``shared_scale`` uses one latency scale for every panel (to compare runs); otherwise each
    panel scales to its own maximum (to read a fast operation next to a blocked one).
    ``languages`` writes every label in each of them, for the bilingual HTML report; the first
    one names the chart for screen readers.
    """
    drawn = [p for p in panels if p.points]
    if not drawn:
        return ""
    x_min = min(min(pt.start_s for pt in p.points) for p in drawn)
    ends = [pt.start_s + pt.latency_ms / 1000 for p in drawn for pt in p.points]
    x_max = max(*ends, *(p.migration_seconds for p in drawn), x_min + 0.001)
    shared_max = max(max(pt.latency_ms for pt in p.points) for p in drawn)
    plot_width = _WIDTH - _LEFT - _RIGHT
    height = _TOP + len(drawn) * (_PANEL_HEIGHT + _GAP)

    def x(value: float) -> float:
        return _LEFT + (value - x_min) / (x_max - x_min) * plot_width

    text = _color("muted", "#57606a")
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_WIDTH} {height}" '
        f'width="{_WIDTH}" height="{height}" font-family="system-ui, sans-serif" '
        f'font-size="12" role="img" aria-label="{escape(_ARIA_LABEL.get(languages[0]))}">',
    ]
    if background:
        parts.append(f'<rect width="100%" height="100%" style="fill:{_color("bg", "#ffffff")}"/>')
    parts.append(
        f'<text x="{_LEFT + plot_width}" y="{_TOP - 10}" text-anchor="end" '
        f'style="fill:{text}">{_label(_SHADED, languages)}</text>'
    )
    for index, panel in enumerate(drawn):
        y0 = _TOP + index * (_PANEL_HEIGHT + _GAP)
        y_max = (shared_max if shared_scale else max(pt.latency_ms for pt in panel.points)) * 1.1
        y_max = max(y_max, 1.0)

        def y(value: float, base: float = y0, top: float = y_max) -> float:
            return base + _PANEL_HEIGHT - min(value, top) / top * _PANEL_HEIGHT

        parts.append(
            f'<text x="{_LEFT}" y="{y0 - 10}" font-weight="600" '
            f'style="fill:{_color("fg", "#1f2328")}">{_label(panel.title, languages)}</text>'
        )
        shade_width = max(x(panel.migration_seconds) - x(0), 1)
        parts.append(
            f'<rect x="{x(0):.1f}" y="{y0}" width="{shade_width:.1f}" '
            f'height="{_PANEL_HEIGHT}" style="fill:{_color("shade", "#fde2e1")}"/>'
        )
        axis = _color("axis", "#8c959f")
        parts.append(
            f'<path d="M{_LEFT} {y0} V{y0 + _PANEL_HEIGHT} H{_LEFT + plot_width}" '
            f'style="fill:none;stroke:{axis}"/>'
        )
        for tick in (0.0, y_max / 2, y_max):
            label = f"{tick:,.1f} ms" if y_max < 10 else f"{tick:,.0f} ms"
            parts.append(
                f'<text x="{_LEFT - 6}" y="{y(tick) + 4:.1f}" text-anchor="end" '
                f'style="fill:{text}">{label}</text>'
            )
        ok, failed = _color("bar", "#0969da"), _color("fail", "#cf222e")
        parts.extend(
            f'<line x1="{x(pt.start_s):.1f}" y1="{y(pt.latency_ms):.1f}" '
            f'x2="{max(x(pt.start_s + pt.latency_ms / 1000), x(pt.start_s) + 1.5):.1f}" '
            f'y2="{y(pt.latency_ms):.1f}" style="stroke:{failed if pt.failed else ok}" '
            'stroke-width="2"/>'
            for pt in panel.points
        )
    bottom = height - 18
    step = _step(x_max - x_min)
    tick = math.ceil(x_min / step) * step
    while tick <= x_max:
        parts.append(
            f'<text x="{x(tick):.1f}" y="{bottom}" text-anchor="middle" '
            f'style="fill:{text}">{tick:g} s</text>'
        )
        tick += step
    parts.append("</svg>")
    return "\n".join(parts) + "\n"
