"""The sessions table: one row per cash session, saying what the bar data holds for it.

Built from timestamps and contract ids only. No price is read, so the table can cover the
sealed years and can be inspected freely. It is the only source of session boundaries:
anything that needs "the 09:30 bar" or "is this day usable" asks this table.

Columns
    root               product root
    session_date       the cash-session date
    rth_open_ts        09:30 New York, in UTC
    rth_close_ts       16:00 New York (13:00 on an early close), in UTC
    is_early_close     the stock exchange closed at 13:00
    expected_bars      minutes between open and close: 390 or 210
    n_rth_bars         one-minute bars actually present between open and close
    is_complete        n_rth_bars equals expected_bars
    held_instrument_id the contract those bars belong to (null if there are none)
    n_instruments      distinct contracts among those bars (1 in clean data)
    is_roll_switch     first session on a new contract: the previous session's bars were
                       on a different one, so a return from yesterday's close spans two contracts
"""

from __future__ import annotations

from datetime import time

import polars as pl

SESSION_COLUMNS = (
    "root",
    "session_date",
    "rth_open_ts",
    "rth_close_ts",
    "is_early_close",
    "expected_bars",
    "n_rth_bars",
    "is_complete",
    "held_instrument_id",
    "n_instruments",
    "is_roll_switch",
)
_NEW_YORK = "America/New_York"


def _with_local_date(structure: pl.DataFrame) -> pl.DataFrame:
    return structure.with_columns(pl.col("ts_open").dt.convert_time_zone(_NEW_YORK).dt.date().alias("local_date"))


def build_sessions(structure: pl.DataFrame, calendar: pl.DataFrame, *, root: str) -> pl.DataFrame:
    """Join bar timestamps to the calendar. `structure` needs ts_open and instrument_id."""
    in_hours = (
        _with_local_date(structure)
        .join(calendar, left_on="local_date", right_on="session_date", how="inner")
        .filter((pl.col("ts_open") >= pl.col("rth_open_ts")) & (pl.col("ts_open") < pl.col("rth_close_ts")))
    )
    per_session = in_hours.group_by("local_date").agg(
        pl.len().cast(pl.UInt32).alias("n_rth_bars"),
        pl.col("instrument_id").n_unique().cast(pl.UInt32).alias("n_instruments"),
        pl.col("instrument_id").sort_by("ts_open").first().alias("held_instrument_id"),
    )
    if per_session.is_empty():
        raise ValueError("no bar falls inside a cash session of the calendar")
    first, last = per_session["local_date"].min(), per_session["local_date"].max()

    sessions = (
        calendar.filter(pl.col("session_date").is_between(first, last, closed="both"))
        .join(per_session, left_on="session_date", right_on="local_date", how="left")
        .sort("session_date")
        .with_columns(
            pl.col("n_rth_bars").fill_null(0),
            pl.col("n_instruments").fill_null(0),
        )
    )
    # The contract of the most recent earlier session that had bars.
    previous = pl.col("held_instrument_id").shift(1).fill_null(strategy="forward")
    return sessions.with_columns(
        pl.lit(root).alias("root"),
        (pl.col("n_rth_bars") == pl.col("expected_bars")).alias("is_complete"),
        (pl.col("held_instrument_id").is_not_null() & previous.is_not_null() & (pl.col("held_instrument_id") != previous))
        .alias("is_roll_switch"),
    ).select(SESSION_COLUMNS)


def off_calendar_activity(structure: pl.DataFrame, calendar: pl.DataFrame) -> pl.DataFrame:
    """Weekdays with bars between 09:30 and 16:00 New York on which the stock exchange was shut.

    Futures trade on some stock-market holidays. These days are not sessions of the study;
    the list exists so that each one can be explained.
    """
    local = pl.col("ts_open").dt.convert_time_zone(_NEW_YORK)
    return (
        _with_local_date(structure)
        .filter((local.dt.time() >= time(9, 30)) & (local.dt.time() < time(16, 0)) & (local.dt.weekday() <= 5))
        .join(calendar.select("session_date"), left_on="local_date", right_on="session_date", how="anti")
        .group_by("local_date")
        .agg(pl.len().cast(pl.UInt32).alias("n_bars"))
        .sort("local_date")
    )
