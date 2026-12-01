"""Render the README demo: ``migrationguard check`` typed and run in a project, as a GIF.

    uv run --with pillow python scripts/demo_gif.py path/to/project

The analysis runs in-process through the same pipeline as the CLI (config, source detection,
rules, text reporter), so the output is real; only the typing and the scrolling are animated.
Paths are shown with forward slashes, as on Linux and macOS. Pillow is only needed here, so it
is not a project dependency.
"""

from __future__ import annotations

import argparse
import io
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from rich.color import Color
from rich.console import Console
from rich.style import Style
from rich.terminal_theme import TerminalTheme
from rich.text import Text

from migrationguard.analysis.engine import analyze
from migrationguard.config.loader import load_settings
from migrationguard.reporting.text_reporter import TextReporter
from migrationguard.rules.registry import enabled_rules
from migrationguard.sources.detector import load_units

ROOT = Path(__file__).resolve().parent.parent
COMMAND = "migrationguard check"

# GitHub dark colors, so the GIF matches the page it is shown on.
BACKGROUND = (13, 17, 23)
TITLE_BAR = (22, 27, 34)
FOREGROUND = (230, 237, 243)
# Normal ANSI colors, then their bright variants.
ANSI_COLORS = [
    (72, 79, 88),
    (255, 123, 114),
    (63, 185, 80),
    (210, 153, 34),
    (88, 166, 255),
    (188, 140, 255),
    (57, 197, 207),
    (177, 186, 196),
    (110, 118, 129),
    (255, 161, 152),
    (86, 211, 100),
    (227, 179, 65),
    (121, 192, 255),
    (210, 168, 255),
    (86, 212, 221),
    (240, 246, 252),
]
THEME = TerminalTheme(BACKGROUND, FOREGROUND, ANSI_COLORS[:8], ANSI_COLORS[8:])
PROMPT_COLOR = (86, 211, 100)
DOT_COLORS = ((255, 95, 86), (255, 189, 46), (39, 201, 63))

FONT_CANDIDATES = (
    ("C:/Windows/Fonts/consola.ttf", "C:/Windows/Fonts/consolab.ttf"),
    (
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    ),
    ("/System/Library/Fonts/Menlo.ttc", "/System/Library/Fonts/Menlo.ttc"),
)

# Frame timing in milliseconds.
TYPE_MS = 70
RUN_MS = 900
FAST_LINE_MS = 35
SLOW_LINE_MS = 110
ERROR_HOLD_MS = 2600
END_HOLD_MS = 6000


@dataclass
class Fonts:
    regular: ImageFont.FreeTypeFont
    bold: ImageFont.FreeTypeFont
    cell_width: float
    line_height: int


@dataclass
class Screen:
    fonts: Fonts
    columns: int
    rows: int
    title: str
    prompt: str


def load_fonts(path: str | None, size: int) -> Fonts:
    pairs = [(path, path)] if path else list(FONT_CANDIDATES)
    for regular, bold in pairs:
        if regular and bold and Path(regular).is_file():
            regular_font = ImageFont.truetype(regular, size)
            bold_font = ImageFont.truetype(bold, size)
            return Fonts(
                regular_font,
                bold_font,
                regular_font.getlength("M"),
                round(size * 1.45),
            )
    sys.exit("no monospace font found; pass --font path/to/font.ttf")


def report_lines(project: Path) -> list[str]:
    """The colored text report for ``project``, one logical line per item (ANSI escapes)."""
    previous = Path.cwd()
    os.chdir(project)  # file paths in the report are relative to the working directory
    try:
        loaded = load_settings(Path())
        units = load_units([Path()], loaded.settings, loaded.root)
        result = analyze(units, enabled_rules(loaded.settings), loaded.settings)
    finally:
        os.chdir(previous)
    console = Console(
        file=io.StringIO(),
        record=True,
        force_terminal=True,
        color_system="truecolor",
        highlight=False,
        soft_wrap=True,
        width=1000,
    )
    TextReporter(console).render(result)
    return console.export_text(styles=True).splitlines()


def is_file_header(text: Text) -> bool:
    return bool(text.plain) and not text.plain.startswith(" ")


def rgb(color: Color | None, *, foreground: bool) -> tuple[int, int, int]:
    if color is None:
        return FOREGROUND if foreground else BACKGROUND
    return color.get_truecolor(THEME, foreground=foreground)


def draw_line(
    draw: ImageDraw.ImageDraw, text: Text, *, x0: int, y: int, fonts: Fonts, console: Console
) -> None:
    column = 0
    for segment in text.render(console, end=""):
        style = segment.style or Style()
        color = rgb(style.color, foreground=True)
        if style.dim:
            color = tuple((c + b) // 2 for c, b in zip(color, BACKGROUND, strict=True))  # type: ignore[assignment]
        font = fonts.bold if style.bold else fonts.regular
        x = x0 + round(column * fonts.cell_width)
        draw.text((x, y), segment.text, font=font, fill=color)
        if style.underline:
            width = round(len(segment.text) * fonts.cell_width)
            underline_y = y + fonts.line_height - 5
            draw.line((x, underline_y, x + width, underline_y), fill=color)
        column += len(segment.text)


def render_frame(lines: list[Text], screen: Screen, *, cursor: bool) -> Image.Image:
    fonts, columns, rows, title = screen.fonts, screen.columns, screen.rows, screen.title
    padding = 18
    bar = 34
    width = round(columns * fonts.cell_width) + 2 * padding
    height = rows * fonts.line_height + 2 * padding + bar
    image = Image.new("RGB", (width, height), BACKGROUND)
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, width, bar), fill=TITLE_BAR)
    for index, dot in enumerate(DOT_COLORS):
        cx = 18 + index * 20
        draw.ellipse((cx - 6, bar // 2 - 6, cx + 6, bar // 2 + 6), fill=dot)
    title_width = fonts.regular.getlength(title)
    draw.text(((width - title_width) / 2, 9), title, font=fonts.regular, fill=(139, 148, 158))

    console = Console(width=columns, color_system="truecolor", force_terminal=True)
    visible = lines[-rows:]
    for row, text in enumerate(visible):
        y = bar + padding + row * fonts.line_height
        draw_line(draw, text, x0=padding, y=y, fonts=fonts, console=console)
    if cursor and visible:
        row = len(visible) - 1
        x = padding + round(len(visible[-1].plain) * fonts.cell_width)
        y = bar + padding + row * fonts.line_height
        draw.rectangle(
            (x, y + 2, x + round(fonts.cell_width) - 1, y + fonts.line_height - 3), fill=FOREGROUND
        )
    return image


def prompt(prompt_text: str, typed: str) -> Text:
    text = Text()
    text.append(prompt_text, Style(color=Color.from_rgb(*PROMPT_COLOR), bold=True))
    text.append(" ")
    text.append(typed)
    return text


def wrap(line: Text, console: Console, columns: int) -> list[Text]:
    """Wrap ``line`` to ``columns``, keeping its indentation on the continuation lines."""
    indent = len(line.plain) - len(line.plain.lstrip(" "))
    if not line.plain:
        return [Text()]
    wrapped = line[indent:].wrap(console, columns - indent)
    return [Text(" " * indent) + part for part in wrapped]


def build_frames(report: list[str], screen: Screen) -> tuple[list[Image.Image], list[int]]:
    columns, prompt_text = screen.columns, screen.prompt
    wrap_console = Console(width=columns, color_system="truecolor", force_terminal=True)
    frames: list[Image.Image] = []
    durations: list[int] = []

    def add(lines: list[Text], duration: int, *, cursor: bool = False) -> None:
        frames.append(render_frame(lines, screen, cursor=cursor))
        durations.append(duration)

    add([prompt(prompt_text, "")], 900, cursor=True)
    for end in range(1, len(COMMAND) + 1):
        add([prompt(prompt_text, COMMAND[:end])], TYPE_MS, cursor=True)
    transcript = [prompt(prompt_text, COMMAND)]
    add(transcript, RUN_MS)

    in_error = False
    pending_fast = 0
    for raw in report:
        logical = Text.from_ansi(raw)
        if is_file_header(logical):
            logical = Text.from_ansi(raw.replace("\\", "/"))
        stripped = logical.plain.strip()
        starts_finding = stripped[:1].isdigit() and ":" in stripped.split(" ")[0]
        if starts_finding:
            in_error = " error " in f" {stripped} "
        transcript.extend(wrap(logical, wrap_console, columns))
        if in_error:
            add(list(transcript), SLOW_LINE_MS)
            if stripped.startswith("Fix:"):
                durations[-1] = ERROR_HOLD_MS
                in_error = False
            pending_fast = 0
            continue
        pending_fast += 1
        if pending_fast == 2:  # warnings scroll by two lines per frame
            add(list(transcript), FAST_LINE_MS)
            pending_fast = 0
    transcript.append(Text())
    transcript.append(prompt(prompt_text, ""))
    add(transcript, END_HOLD_MS, cursor=True)
    return frames, durations


def build_palette() -> Image.Image:
    """A fixed palette: every color drawn, plus its anti-aliasing ramp toward the background.

    A palette computed from the pixels (median cut) merges the few red pixels of "error" into
    the yellow of "warning"; this one keeps every color exact and is the same for all frames.
    """
    text_colors = [FOREGROUND, PROMPT_COLOR, *ANSI_COLORS]
    title_colors = [(139, 148, 158), *DOT_COLORS]
    colors: list[tuple[int, int, int]] = []
    for base, targets in ((BACKGROUND, text_colors), (TITLE_BAR, title_colors)):
        for target in targets:
            for step in range(7):
                ratio = step / 6
                red, green, blue = (
                    round(b + (t - b) * ratio) for b, t in zip(base, target, strict=True)
                )
                colors.append((red, green, blue))
    unique = list(dict.fromkeys(colors))[:256]
    flat = [channel for color in unique for channel in color]
    palette = Image.new("P", (1, 1))
    palette.putpalette(flat + [0] * (768 - len(flat)))
    return palette


def save_gif(frames: list[Image.Image], durations: list[int], output: Path) -> None:
    palette = build_palette()
    indexed = [frame.quantize(palette=palette, dither=Image.Dither.NONE) for frame in frames]
    output.parent.mkdir(parents=True, exist_ok=True)
    indexed[0].save(
        output,
        save_all=True,
        append_images=indexed[1:],
        duration=durations,
        loop=0,
        optimize=True,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("project", type=Path, help="Project to run `migrationguard check` in")
    parser.add_argument("--output", type=Path, default=ROOT / "docs/images/check-demo.gif")
    parser.add_argument("--prompt", default="shop-api $")
    parser.add_argument("--title", default="migrationguard check")
    parser.add_argument("--columns", type=int, default=104)
    parser.add_argument("--rows", type=int, default=26)
    parser.add_argument("--font-size", type=int, default=15)
    parser.add_argument("--font", help="Monospace .ttf to use instead of the system one")
    args = parser.parse_args()

    screen = Screen(
        load_fonts(args.font, args.font_size), args.columns, args.rows, args.title, args.prompt
    )
    report = report_lines(args.project.resolve())
    frames, durations = build_frames(report, screen)
    save_gif(frames, durations, args.output)
    seconds = sum(durations) / 1000
    size_kb = args.output.stat().st_size / 1024
    print(f"{args.output}: {len(frames)} frames, {seconds:.1f} s, {size_kb:.0f} kB")


if __name__ == "__main__":
    main()
