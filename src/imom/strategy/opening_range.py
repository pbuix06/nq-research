"""The opening range and the first break of it (task C3). Pure and incremental.

The range is the highest high and the lowest low of the first 30 one-minute bars of the
cash session, 09:30 to 09:59 New York. It exists only if every one of those minutes has a
bar. A later bar breaks the range upward if it trades strictly above the high, downward
if it trades strictly below the low. Touching a level is not a break.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from imom.core import NS_PER_MINUTE, Bar

Break = Literal["up", "down", "both"]


@dataclass(frozen=True)
class Levels:
    high: float
    low: float


class OpeningRange:
    """Collects the bars of one session's range window."""

    def __init__(self, open_ns: int, *, minutes: int = 30) -> None:
        if minutes < 1:
            raise ValueError("the range needs at least one minute")
        self.open_ns = open_ns
        self.end_ns = open_ns + minutes * NS_PER_MINUTE
        self.minutes = minutes
        self._seen: set[int] = set()
        self._high = float("-inf")
        self._low = float("inf")

    def add(self, bar: Bar) -> None:
        """Take a bar into the range if it lies inside the window; ignore it otherwise."""
        if not (self.open_ns <= bar.ts_open < self.end_ns) or bar.ts_open in self._seen:
            return
        self._seen.add(bar.ts_open)
        self._high = max(self._high, bar.high)
        self._low = min(self._low, bar.low)

    @property
    def complete(self) -> bool:
        return len(self._seen) == self.minutes

    @property
    def levels(self) -> Levels | None:
        return Levels(self._high, self._low) if self.complete else None


def first_break(bar: Bar, levels: Levels) -> Break | None:
    """Which side of the range this one bar trades through, if any."""
    up, down = bar.high > levels.high, bar.low < levels.low
    if up and down:
        return "both"
    return "up" if up else "down" if down else None


def first_break_after(bars: Iterable[Bar], levels: Levels) -> tuple[Break, Bar] | None:
    """The first bar, in the order given, that breaks the range, with the side it breaks."""
    for bar in bars:
        side = first_break(bar, levels)
        if side is not None:
            return side, bar
    return None
