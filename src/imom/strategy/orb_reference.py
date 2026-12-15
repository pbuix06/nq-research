"""The opening-range first-break rule (hypothesis H1), as a short vectorised reference.

The rule, exactly as explored in October 2026 and frozen in the spec:

    1. The opening range is the highest high and lowest low of the first 30 one-minute
       bars of the cash session (09:30 to 09:59 New York).
    2. From 10:00, the first bar whose high is above the range high opens a long position;
       the first bar whose low is below the range low opens a short. Only the first such
       bar counts. A bar that does both voids the day.
    3. Entry price is the range level itself. Exit is the close of the session's last bar
       (the 16:00 price). No stop, no re-entry.

"Above" is strict: a bar that only touches the level has not traded through it.

Entry at the level is the most favourable fill a stop order could get. A bar that opens
already beyond the level would in reality fill at its open or worse; those trades are
counted (`opened_beyond_level`) so that later fill models can be compared against this one.

This is a reference implementation: a few joins, easy to read and to check by hand. The
session-loop engine built later must reproduce its output exactly.
"""

from __future__ import annotations

import math
from typing import Any

import polars as pl

from imom.stats import hac_mean

TRADE_COLUMNS = (
    "session_date",
    "or_high",
    "or_low",
    "broke_high",
    "broke_low",
    "outcome",
    "entry_ts",
    "entry_px",
    "exit_px",
    "payoff_points",
    "opened_beyond_level",
)
_NEW_YORK = "America/New_York"


def first_break_trades(bars: pl.DataFrame, sessions: pl.DataFrame, *, range_minutes: int = 30) -> pl.DataFrame:
    """Apply the rule to every session in `sessions`.

    `bars` needs ts_open, open, high, low, close and must hold one contract per minute.
    `sessions` needs session_date, rth_open_ts, rth_close_ts and should contain only
    sessions the caller considers usable (complete, not an early close, and so on).

    One row per session. `outcome` is "long", "short", "no_break" or "void_both_sides";
    payoff_points is null unless a trade was opened. broke_high and broke_low say whether
    each side was exceeded at any time after the range, whatever happened first.
    """
    window = sessions.select("session_date", "rth_open_ts", "rth_close_ts").with_columns(
        (pl.col("rth_open_ts") + pl.duration(minutes=range_minutes)).alias("range_end_ts")
    )
    in_session = (
        bars.with_columns(pl.col("ts_open").dt.convert_time_zone(_NEW_YORK).dt.date().alias("session_date"))
        .join(window, on="session_date", how="inner")
        .filter((pl.col("ts_open") >= pl.col("rth_open_ts")) & (pl.col("ts_open") < pl.col("rth_close_ts")))
    )
    opening = in_session.filter(pl.col("ts_open") < pl.col("range_end_ts")).group_by("session_date").agg(
        pl.col("high").max().alias("or_high"), pl.col("low").min().alias("or_low"), pl.len().alias("n_range_bars")
    )
    short_ranges = opening.filter(pl.col("n_range_bars") != range_minutes)
    if short_ranges.height or opening.height != window.height:
        raise ValueError("a session lacks bars in its opening range; pass only complete sessions")
    last_bar = in_session.group_by("session_date").agg(pl.col("close").sort_by("ts_open").last().alias("exit_px"))

    after = (
        in_session.filter(pl.col("ts_open") >= pl.col("range_end_ts"))
        .join(opening, on="session_date")
        .with_columns((pl.col("high") > pl.col("or_high")).alias("up"), (pl.col("low") < pl.col("or_low")).alias("down"))
    )
    ever = after.group_by("session_date").agg(pl.col("up").any().alias("broke_high"), pl.col("down").any().alias("broke_low"))
    first = (
        after.filter(pl.col("up") | pl.col("down"))
        .sort("ts_open")
        .group_by("session_date", maintain_order=True)
        .first()
        .select("session_date", pl.col("ts_open").alias("entry_ts"), pl.col("open").alias("entry_bar_open"), "up", "down")
    )

    is_long = pl.col("up") & ~pl.col("down")
    is_short = pl.col("down") & ~pl.col("up")
    return (
        window.select("session_date")
        .join(opening.drop("n_range_bars"), on="session_date")
        .join(last_bar, on="session_date")
        .join(ever, on="session_date", how="left")
        .join(first, on="session_date", how="left")
        .with_columns(
            pl.col("broke_high").fill_null(False),
            pl.col("broke_low").fill_null(False),
            pl.when(pl.col("entry_ts").is_null())
            .then(pl.lit("no_break"))
            .when(pl.col("up") & pl.col("down"))
            .then(pl.lit("void_both_sides"))
            .when(pl.col("up"))
            .then(pl.lit("long"))
            .otherwise(pl.lit("short"))
            .alias("outcome"),
            pl.when(is_long).then(pl.col("or_high")).when(is_short).then(pl.col("or_low")).alias("entry_px"),
        )
        .with_columns(
            pl.when(is_long)
            .then(pl.col("exit_px") - pl.col("entry_px"))
            .when(is_short)
            .then(pl.col("entry_px") - pl.col("exit_px"))
            .alias("payoff_points"),
            pl.when(is_long)
            .then(pl.col("entry_bar_open") > pl.col("or_high"))
            .when(is_short)
            .then(pl.col("entry_bar_open") < pl.col("or_low"))
            .alias("opened_beyond_level"),
        )
        .sort("session_date")
        .select(TRADE_COLUMNS)
    )


def _mean_and_count(frame: pl.DataFrame) -> dict[str, Any]:
    return {"n": frame.height, "mean_points": float(frame["payoff_points"].mean()) if frame.height else None}


def summarise_trades(trades: pl.DataFrame) -> dict[str, Any]:
    """Counts and averages of a trade table, in index points and before any cost."""
    taken = trades.filter(pl.col("payoff_points").is_not_null())
    payoff = taken["payoff_points"].to_numpy()
    n = payoff.size
    mean, sd = float(payoff.mean()), float(payoff.std(ddof=1))
    robust = hac_mean(payoff)
    long_side = taken.filter(pl.col("outcome") == "long")
    short_side = taken.filter(pl.col("outcome") == "short")
    by_year = taken.group_by(pl.col("session_date").dt.year().alias("year")).agg(
        pl.len().alias("n"), pl.col("payoff_points").mean().alias("mean_points")
    ).sort("year")
    outcomes = dict(trades.group_by("outcome").agg(pl.len()).iter_rows())
    return {
        "unit": "index points per trade, before costs, entry at the range level",
        "n_sessions": trades.height,
        "outcomes": {name: int(outcomes.get(name, 0)) for name in ("long", "short", "no_break", "void_both_sides")},
        "n_trades": n,
        "mean_points": mean,
        "sd_points": sd,
        "t_plain": mean / (sd / math.sqrt(n)),
        "t_newey_west": robust.t,
        "newey_west_lag": robust.lag,
        "win_rate": float((payoff > 0).mean()),
        "long": _mean_and_count(long_side),
        "short": _mean_and_count(short_side),
        "mean_of_side_means": (float(long_side["payoff_points"].mean()) + float(short_side["payoff_points"].mean())) / 2.0,
        "by_year": {str(r["year"]): {"n": r["n"], "mean_points": float(r["mean_points"])} for r in by_year.iter_rows(named=True)},
        "share_broke_high": float(trades["broke_high"].mean()),
        "share_broke_low": float(trades["broke_low"].mean()),
        "share_broke_both": float((trades["broke_high"] & trades["broke_low"]).mean()),
        "median_range_width_points": float((trades["or_high"] - trades["or_low"]).median()),
        "share_opened_beyond_level": float(taken["opened_beyond_level"].mean()),
    }
