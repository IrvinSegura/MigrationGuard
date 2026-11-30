"""Convert character offsets into 1-based line and column numbers."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass


@dataclass(frozen=True)
class Position:
    line: int
    column: int


class LineIndex:
    """Precomputed line starts so each lookup is O(log n)."""

    def __init__(self, text: str) -> None:
        self._starts = [0]
        for index, char in enumerate(text):
            if char == "\n":
                self._starts.append(index + 1)

    def position(self, offset: int) -> Position:
        line_index = bisect_right(self._starts, offset) - 1
        return Position(line=line_index + 1, column=offset - self._starts[line_index] + 1)
