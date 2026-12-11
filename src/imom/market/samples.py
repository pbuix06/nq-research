"""How many sessions a sample will have, counted from the sessions table alone (task D2).

The sessions table holds bar counts and contract ids, no prices, so these counts can be
made for sealed windows. The rules are those the features and the two rules apply
(`imom.features.session`, DECISIONS D-027 and D-028); they are proposals until the owner
fixes them in the pre-registration:

    counting   a full day with every one of its one-minute bars
    has_unit   at least `window` counting sessions before it in the same partition
               (the range unit is built partition by partition)
    eligible   counting, and not a roll-switch session
    trade      eligible and has_unit: the opening-range rule can run and its payoff
               can be put in range units
    pair       trade, and the previous calendar session in the partition is counting:
               r_rod has its 16:00 price, so the pair (r_rod, r_lh) exists
"""

from __future__ import annotations

from datetime import date

import polars as pl

COUNT_NAMES = ("calendar", "counting", "eligible", "has_unit", "trade", "pair")


def flag_sessions(partition_sessions: pl.DataFrame, *, window: int = 20) -> pl.DataFrame:
    """Add the flags above to the sessions of ONE partition (all of them, in any order)."""
    if window < 1:
        raise ValueError("window must be at least 1")
    counting = ~pl.col("is_early_close") & pl.col("is_complete")
    return (
        partition_sessions.sort("session_date")
        .with_columns(counting.alias("counting"))
        .with_columns(
            (pl.col("counting").cast(pl.Int64).cum_sum().shift(1).fill_null(0) >= window).alias("has_unit"),
            (pl.col("counting") & ~pl.col("is_roll_switch")).alias("eligible"),
            pl.col("counting").shift(1).fill_null(False).alias("_previous_counts"),
        )
        .with_columns((pl.col("eligible") & pl.col("has_unit")).alias("trade"))
        .with_columns((pl.col("trade") & pl.col("_previous_counts")).alias("pair"))
        .drop("_previous_counts")
    )


def count_sessions(partition_sessions: pl.DataFrame, start: date, end: date, *, window: int = 20) -> dict[str, int]:
    """Counts for the sessions from `start` to `end`, both included, flagged within their partition."""
    inside = flag_sessions(partition_sessions, window=window).filter(pl.col("session_date").is_between(start, end, closed="both"))
    out = {"calendar": inside.height}
    out.update({name: int(inside[name].sum()) for name in COUNT_NAMES[1:]})
    return out
