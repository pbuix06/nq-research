"""Session features: the range unit and the session returns, each stamped with when it is known.

Definitions (implementation spec, "Definitions")
    P(t)     close of the one-minute bar that ends at New York clock time t
    range    highest high minus lowest low of a session's 09:30-16:00 bars
    R_t      the range unit: the median range of the previous 20 full sessions,
             known before the open of session t
    r_rod    [P_t(15:30) - P_{t-1}(16:00)] / R_t    previous close to the last half-hour
    r_lh     [P_t(16:00) - P_t(15:30)] / R_t        the last half-hour
    r_overnight        [P_t(09:30) - P_{t-1}(16:00)] / R_t
    r_first_half_hour  [P_t(10:00) - P_t(09:30)] / R_t

Readings of points the spec leaves open. Proposals: the owner fixes them in the pre-registration.
    1. A session counts towards the range unit only if it is a full day and has every one
       of its one-minute bars.
    2. "Previous session" is the previous row of the calendar. If it closed early, or lacks
       the bar ending at 16:00, the next session has no r_rod and no r_overnight.
    3. P(t) needs the exact bar. No neighbouring bar stands in for a missing one.
    4. A return exists only when both of its prices come from the same contract.
    5. r_overnight and r_first_half_hour are not defined in the spec. They follow its price
       rule, so that r_rod = r_overnight + r_first_half_hour + (the 10:00 to 15:30 move).

Causality
    A feature's existence and its value depend only on bars that ended at or before its
    `available_at`. In particular r_rod at 15:30 does not wait to learn whether the session
    will turn out complete. Which sessions enter a sample is decided later, by the frozen
    session list, not here.

Output, long format (the spec's `session_features` table)
    root, session_date, feature, version, value, available_at
A feature that does not exist for a session has no row.
"""

from __future__ import annotations

from datetime import timedelta

import polars as pl

FEATURE_VERSION = 1
RANGE_UNIT = "range_unit"
RETURN_FEATURES = ("r_overnight", "r_first_half_hour", "r_rod", "r_lh")
FEATURES = (RANGE_UNIT, *RETURN_FEATURES)
FEATURE_COLUMNS = ("root", "session_date", "feature", "version", "value", "available_at")
DEFAULT_WINDOW = 20
_CALENDAR = ("session_date", "rth_open_ts", "rth_close_ts", "is_early_close", "expected_bars")
_MINUTE = timedelta(minutes=1)
_HALF_HOUR = timedelta(minutes=30)
_STAMP = pl.Datetime("ns", "UTC")


def session_frame(bars: pl.DataFrame, calendar: pl.DataFrame, *, window: int = DEFAULT_WINDOW) -> pl.DataFrame:
    """One row per calendar session: its marks, its range, the range unit and the returns.

    `bars` needs ts_open, instrument_id, high, low, close. `calendar` must hold consecutive
    sessions (rows of `imom.market.load_calendar`): the row above a session is taken as its
    previous session. Sessions without bars keep their row, with nulls. Pass no session
    later than the data reaches: a session after the last bar would still get a range unit,
    computed from what is there.
    """
    if window < 1:
        raise ValueError("window must be at least 1")
    cal = calendar.select(_CALENDAR).sort("session_date")
    bars = bars.select(pl.col("ts_open").cast(_STAMP), "instrument_id", "high", "low", "close").sort("ts_open")
    cal = cal.with_columns(pl.col("rth_open_ts", "rth_close_ts").cast(_STAMP))
    full_day = ~pl.col("is_early_close")

    # The bar that ends at clock time t opens one minute before it.
    marks = cal.with_columns(
        (pl.col("rth_open_ts") - _MINUTE).alias("k_0930"),
        (pl.col("rth_open_ts") + _HALF_HOUR - _MINUTE).alias("k_1000"),
        pl.when(full_day).then(pl.col("rth_close_ts") - _HALF_HOUR - _MINUTE).alias("k_1530"),
        pl.when(full_day).then(pl.col("rth_close_ts") - _MINUTE).alias("k_1600"),
    ).with_columns(pl.col("k_0930", "k_1000", "k_1530", "k_1600").cast(_STAMP))  # arithmetic may change the time unit
    for mark in ("0930", "1000", "1530", "1600"):
        price = bars.select(
            pl.col("ts_open").alias(f"k_{mark}"), pl.col("close").alias(f"p_{mark}"), pl.col("instrument_id").alias(f"i_{mark}")
        )
        marks = marks.join(price, on=f"k_{mark}", how="left")

    in_hours = bars.join_asof(
        cal.select("session_date", "rth_open_ts", "rth_close_ts"), left_on="ts_open", right_on="rth_open_ts", strategy="backward"
    ).filter(pl.col("ts_open") < pl.col("rth_close_ts"))
    per_session = in_hours.group_by("session_date").agg(
        pl.len().cast(pl.UInt32).alias("n_rth_bars"), pl.col("high").max().alias("rth_high"), pl.col("low").min().alias("rth_low")
    )
    frame = (
        marks.join(per_session, on="session_date", how="left")
        .sort("session_date")
        .with_columns(pl.col("n_rth_bars").fill_null(0))
        .with_columns((full_day & (pl.col("n_rth_bars") == pl.col("expected_bars"))).alias("counts_for_range"))
        .with_columns(pl.when(pl.col("counts_for_range")).then(pl.col("rth_high") - pl.col("rth_low")).alias("range"))
    )

    # Median over the last `window` counting sessions, attached to every later session
    # until the next counting one. Joining on the day before keeps today's own range out.
    counting = (
        frame.filter(pl.col("counts_for_range"))
        .select(
            pl.col("session_date").alias("unit_from"),
            pl.col("range").rolling_median(window_size=window).alias("range_unit"),
        )
        .filter(pl.col("range_unit").is_not_null())
    )
    frame = frame.with_columns(pl.col("session_date").dt.offset_by("-1d").alias("day_before")).join_asof(
        counting, left_on="day_before", right_on="unit_from", strategy="backward"
    )

    unit = pl.when(pl.col("range_unit") > 0).then(pl.col("range_unit"))
    prev_close, prev_contract = pl.col("p_1600").shift(1), pl.col("i_1600").shift(1)

    def ret(end: str, start: pl.Expr, same_contract: pl.Expr) -> pl.Expr:
        return pl.when(same_contract).then((pl.col(end) - start) / unit)

    return frame.with_columns(
        ret("p_0930", prev_close, pl.col("i_0930") == prev_contract).alias("r_overnight"),
        ret("p_1000", pl.col("p_0930"), pl.col("i_1000") == pl.col("i_0930")).alias("r_first_half_hour"),
        ret("p_1530", prev_close, pl.col("i_1530") == prev_contract).alias("r_rod"),
        ret("p_1600", pl.col("p_1530"), pl.col("i_1600") == pl.col("i_1530")).alias("r_lh"),
        # Which sessions are "the previous 20 that count" is settled only once the previous
        # calendar session has closed, whether or not that one counts.
        pl.col("rth_close_ts").shift(1).alias("at_range_unit"),
        pl.col("rth_open_ts").alias("at_r_overnight"),
        (pl.col("rth_open_ts") + _HALF_HOUR).alias("at_r_first_half_hour"),
        (pl.col("rth_close_ts") - _HALF_HOUR).alias("at_r_rod"),
        pl.col("rth_close_ts").alias("at_r_lh"),
    ).drop("day_before", "unit_from", "k_0930", "k_1000", "k_1530", "k_1600")


def to_long(frame: pl.DataFrame, *, root: str, features: tuple[str, ...] = FEATURES) -> pl.DataFrame:
    """The spec's long table: one row per session and feature that exists."""
    unknown = sorted(set(features) - set(FEATURES))
    if unknown:
        raise ValueError(f"unknown features: {unknown}")
    parts = [
        frame.filter(pl.col(name).is_not_null()).select(
            pl.lit(root).alias("root"),
            "session_date",
            pl.lit(name).alias("feature"),
            pl.lit(FEATURE_VERSION, dtype=pl.UInt16).alias("version"),
            pl.col(name).cast(pl.Float64).alias("value"),
            pl.col(f"at_{name}").cast(_STAMP).alias("available_at"),
        )
        for name in features
    ]
    return pl.concat(parts).sort("session_date", "feature")


def session_features(
    bars: pl.DataFrame, calendar: pl.DataFrame, *, root: str, window: int = DEFAULT_WINDOW, features: tuple[str, ...] = FEATURES
) -> pl.DataFrame:
    """`session_frame` in long format."""
    return to_long(session_frame(bars, calendar, window=window), root=root, features=features)
