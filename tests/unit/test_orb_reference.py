"""Golden cases for the opening-range rule: every payoff below is worked out by hand."""

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import polars as pl
import pytest

from imom.market import load_calendar
from imom.strategy import TRADE_COLUMNS, first_break_trades, summarise_trades

REPO = Path(__file__).resolve().parents[2]
UTC = timezone.utc
# Nine full stock-exchange days in July 2024 (the 3rd is an early close, the 4th a holiday).
DAYS = [date(2024, 7, d) for d in (1, 2, 5, 8, 9, 10, 11, 12, 15)]


@pytest.fixture(scope="module")
def sessions():
    calendar = load_calendar(REPO / "configs" / "sessions_xnys.csv")
    return calendar.filter(pl.col("session_date").is_in(DAYS))


def session_bars(day, changes=None, n=390):
    """A flat session at 100 whose opening range is 99 to 101; `changes` overrides single bars.

    Minute 0 is 09:30 New York (13:30 UTC in July). The range high is set at minute 5 and
    the range low at minute 10.
    """
    start = datetime(day.year, day.month, day.day, 13, 30, tzinfo=UTC)
    rows = [{"ts_open": start + timedelta(minutes=m), "open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0} for m in range(n)]
    rows[5]["high"] = 101.0
    rows[10]["low"] = 99.0
    for minute, values in (changes or {}).items():
        rows[minute].update(values)
    return rows


CASES = {
    DAYS[0]: {45: dict(high=102.0), 389: dict(close=103.0, high=103.0)},  # breaks up, closes at 103: +2.00
    DAYS[1]: {60: dict(low=98.0), 389: dict(close=97.5, low=97.5)},  # breaks down, closes at 97.5: +1.50
    DAYS[2]: {45: dict(high=101.0), 100: dict(low=98.75), 389: dict(close=99.5)},  # a touch is not a break; short at 99, closes 99.5: -0.50
    DAYS[3]: {50: dict(high=102.0, low=98.0)},  # both sides in one bar: void
    DAYS[4]: {},  # never leaves the range: no trade
    DAYS[5]: {45: dict(open=101.5, high=102.0), 389: dict(close=100.5)},  # opens beyond the level; still entered at 101: -0.50
    DAYS[6]: {45: dict(high=102.0), 200: dict(low=98.0)},  # up first, down later: long, closes flat at 100: -1.00
    DAYS[7]: {45: dict(high=102.0), 389: dict(close=99.5)},  # long that loses: -1.50
    DAYS[8]: {389: dict(high=102.0, close=101.75)},  # breaks in the very last minute: +0.75
}


def frame(rows):
    return pl.DataFrame(rows).with_columns(pl.col("ts_open").cast(pl.Datetime("ns", "UTC")))


@pytest.fixture(scope="module")
def trades(sessions):
    bars = frame([row for day, changes in CASES.items() for row in session_bars(day, changes)])
    return first_break_trades(bars, sessions)


def test_one_row_per_session_with_the_expected_outcomes(trades):
    assert tuple(trades.columns) == TRADE_COLUMNS
    assert trades["session_date"].to_list() == DAYS
    assert trades["outcome"].to_list() == ["long", "short", "short", "void_both_sides", "no_break", "long", "long", "long", "long"]
    assert trades["or_high"].unique().to_list() == [101.0] and trades["or_low"].unique().to_list() == [99.0]


def test_payoffs_worked_by_hand(trades):
    assert trades["payoff_points"].to_list() == [2.0, 1.5, -0.5, None, None, -0.5, -1.0, -1.5, 0.75]
    assert trades["entry_px"].to_list() == [101.0, 99.0, 99.0, None, None, 101.0, 101.0, 101.0, 101.0]
    assert trades["exit_px"].to_list() == [103.0, 97.5, 99.5, 100.0, 100.0, 100.5, 100.0, 99.5, 101.75]


def test_entry_is_the_first_bar_through_a_level(trades):
    by_day = {r["session_date"]: r for r in trades.iter_rows(named=True)}
    assert by_day[DAYS[0]]["entry_ts"] == datetime(2024, 7, 1, 13, 30, tzinfo=UTC) + timedelta(minutes=45)
    assert by_day[DAYS[2]]["entry_ts"] == datetime(2024, 7, 5, 13, 30, tzinfo=UTC) + timedelta(minutes=100)  # not the touch at 45
    assert by_day[DAYS[8]]["entry_ts"] == datetime(2024, 7, 15, 13, 30, tzinfo=UTC) + timedelta(minutes=389)
    assert by_day[DAYS[4]]["entry_ts"] is None


def test_side_flags(trades):
    assert trades["broke_high"].to_list() == [True, False, False, True, False, True, True, True, True]
    assert trades["broke_low"].to_list() == [False, True, True, True, False, False, True, False, False]
    assert trades["opened_beyond_level"].to_list() == [False, False, False, None, None, True, False, False, False]


def test_summary(trades):
    s = summarise_trades(trades)
    assert s["n_sessions"] == 9 and s["n_trades"] == 7
    assert s["outcomes"] == {"long": 5, "short": 2, "no_break": 1, "void_both_sides": 1}
    assert s["mean_points"] == pytest.approx(0.75 / 7)
    assert s["win_rate"] == pytest.approx(3 / 7)
    assert s["long"] == {"n": 5, "mean_points": pytest.approx(-0.05)}
    assert s["short"] == {"n": 2, "mean_points": pytest.approx(0.5)}
    assert s["mean_of_side_means"] == pytest.approx(0.225)
    assert s["by_year"] == {"2024": {"n": 7, "mean_points": pytest.approx(0.75 / 7)}}
    assert (s["share_broke_high"], s["share_broke_low"], s["share_broke_both"]) == (pytest.approx(6 / 9), pytest.approx(4 / 9), pytest.approx(2 / 9))
    assert s["median_range_width_points"] == 2.0 and s["share_opened_beyond_level"] == pytest.approx(1 / 7)
    payoffs = [2.0, 1.5, -0.5, -0.5, -1.0, -1.5, 0.75]
    mean = sum(payoffs) / 7
    sd = (sum((p - mean) ** 2 for p in payoffs) / 6) ** 0.5
    assert s["t_plain"] == pytest.approx(mean / (sd / 7**0.5))


def test_a_shorter_range_changes_the_levels(sessions):
    # With a 5-minute range the high at minute 5 is itself the first break (flat range 100-100, high 101 > 100).
    bars = frame(session_bars(DAYS[0]))
    (row,) = first_break_trades(bars, sessions.filter(pl.col("session_date") == DAYS[0]), range_minutes=5).iter_rows(named=True)
    assert (row["or_high"], row["or_low"], row["outcome"], row["entry_px"]) == (100.0, 100.0, "long", 100.0)
    assert row["entry_ts"] == datetime(2024, 7, 1, 13, 35, tzinfo=UTC)


def test_bars_outside_the_listed_sessions_are_ignored(sessions):
    bars = frame(session_bars(DAYS[0], CASES[DAYS[0]]) + session_bars(date(2024, 7, 4), {45: dict(high=500.0)}))
    out = first_break_trades(bars, sessions.filter(pl.col("session_date") == DAYS[0]))
    assert out["session_date"].to_list() == [DAYS[0]] and out["payoff_points"].to_list() == [2.0]


def test_incomplete_opening_ranges_are_refused(sessions):
    one = sessions.filter(pl.col("session_date") == DAYS[0])
    rows = session_bars(DAYS[0])
    del rows[7]  # a missing minute inside the range
    with pytest.raises(ValueError, match="opening range"):
        first_break_trades(frame(rows), one)
    with pytest.raises(ValueError, match="opening range"):
        first_break_trades(frame(session_bars(DAYS[1])), one)  # the session has no bars at all
