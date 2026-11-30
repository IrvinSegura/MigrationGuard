"""Path helpers shared by the sources."""

from __future__ import annotations

from pathlib import Path


def display_path(path: Path) -> Path:
    """``path`` relative to the working directory when it is inside it, for shorter output."""
    try:
        return path.resolve().relative_to(Path.cwd().resolve())
    except ValueError:  # Outside the working directory (or on another drive on Windows).
        return path
