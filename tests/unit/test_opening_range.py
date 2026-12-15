"""Golden cases for the opening range and the first break of it (task C3)."""

import pytest

from imom.core import NS_PER_MINUTE, Bar
from imom.strategy import Levels, OpeningRange, first_break, first_break_after

OPEN = 1_782_135_000 * 10**9  # 2026-06-22 13:30 UTC, 09:30 New York
LEVELS = Levels(high=101.0, low=99.0)


def bar(minute: int, *, high: float = 100.0, low: float = 100.0) -> Bar:
    return Bar(OPEN + minute * NS_PER_MINUTE, 9, 100.0, high, low, 100.0, 10)


def filled_range(skip=()):
    rng = OpeningRange(OPEN)
    for m in range(30):
        if m not in skip:
            rng.add(bar(m, high=101.0 if m == 5 else 100.0, low=99.0 if m == 10 else 100.0))
    return rng


def test_the_range_is_the_extremes_of_its_thirty_bars():
    rng = filled_range()
    assert rng.complete and rng.levels == LEVELS


def test_no_levels_until_every_minute_has_a_bar():
    rng = OpeningRange(OPEN)
    for m in range(29):
        rng.add(bar(m, high=101.0, low=99.0))
        assert rng.levels is None
    rng.add(bar(29))
    assert rng.levels == LEVELS
    assert filled_range(skip=(7,)).levels is None  # one minute never traded


def test_bars_outside_the_window_and_repeats_are_ignored():
    rng = filled_range()
    rng.add(bar(-1, high=500.0, low=1.0))  # the minute before the open
    rng.add(bar(30, high=500.0, low=1.0))  # 10:00, the first minute after the range
    rng.add(bar(5, high=500.0, low=1.0))  # a minute already taken
    assert rng.levels == LEVELS


@pytest.mark.parametrize(
    ("high", "low", "expected"),
    [
        (101.25, 100.0, "up"),  # break up
        (100.0, 98.75, "down"),  # break down
        (101.25, 98.75, "both"),  # both sides in one bar
        (100.5, 99.5, None),  # no break
        (101.0, 99.0, None),  # touching both levels is not a break
        (101.0, 98.75, "down"),  # touch above, break below
    ],
)
def test_first_break_golden_cases(high, low, expected):
    assert first_break(bar(40, high=high, low=low), LEVELS) == expected


def test_only_the_first_breaking_bar_counts():
    bars = [bar(30), bar(31, high=101.0), bar(32, low=98.0), bar(33, high=105.0)]
    side, hit = first_break_after(bars, LEVELS)
    assert side == "down" and hit is bars[2]
    assert first_break_after([bar(30), bar(31, high=101.0)], LEVELS) is None
    assert first_break_after([], LEVELS) is None


def test_a_range_needs_at_least_a_minute():
    with pytest.raises(ValueError):
        OpeningRange(OPEN, minutes=0)
