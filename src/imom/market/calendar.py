"""The cash-session calendar: the days the New York Stock Exchange was open, and until when.

Why the stock exchange and not the futures exchange: every hypothesis in the study is
about the cash session, 09:30 to 16:00 New York. The close effect is tied to rebalancing
at the cash close. Index futures also trade on days the stock exchange is shut; those days
have no cash session and are not part of the study.

The calendar is a committed file, configs/sessions_xnys.csv, so a library upgrade cannot
silently change which days count. `load_calendar` checks the file's internal consistency
every time it is read.
"""

from __future__ import annotations

from datetime import time
from pathlib import Path

import polars as pl

CALENDAR_COLUMNS = ("session_date", "rth_open_ts", "rth_close_ts", "is_early_close", "expected_bars")
_NEW_YORK = "America/New_York"
_STAMP = "%Y-%m-%dT%H:%M:%SZ"


class CalendarError(ValueError):
    """The calendar file is malformed or inconsistent."""


def load_calendar(path: str | Path) -> pl.DataFrame:
    """Read the session calendar.

    Columns: session_date, rth_open_ts and rth_close_ts (UTC), is_early_close, and
    expected_bars, the number of one-minute bars between open and close (390, or 210
    on an early close).
    """
    raw = pl.read_csv(path, comment_prefix="#", infer_schema=False)
    if raw.columns != ["date", "open_utc", "close_utc", "early_close"]:
        raise CalendarError(f"{path}: unexpected columns {raw.columns}")
    cal = raw.select(
        pl.col("date").str.to_date("%Y-%m-%d").alias("session_date"),
        pl.col("open_utc").str.to_datetime(_STAMP, time_unit="ns", time_zone="UTC").alias("rth_open_ts"),
        pl.col("close_utc").str.to_datetime(_STAMP, time_unit="ns", time_zone="UTC").alias("rth_close_ts"),
        (pl.col("early_close") == "1").alias("is_early_close"),
    ).with_columns(
        (pl.col("rth_close_ts") - pl.col("rth_open_ts")).dt.total_minutes().cast(pl.UInt32).alias("expected_bars")
    )

    local_open = pl.col("rth_open_ts").dt.convert_time_zone(_NEW_YORK)
    local_close = pl.col("rth_close_ts").dt.convert_time_zone(_NEW_YORK)
    problems = cal.select(
        (pl.col("session_date").diff().dt.total_days() <= 0).sum().alias("dates not strictly increasing"),
        (local_open.dt.date() != pl.col("session_date")).sum().alias("open on another day"),
        (local_open.dt.time() != time(9, 30)).sum().alias("open not at 09:30 New York"),
        (~pl.col("is_early_close") & (local_close.dt.time() != time(16, 0))).sum().alias("full day not closing at 16:00"),
        (pl.col("is_early_close") & (local_close.dt.time() != time(13, 0))).sum().alias("early close not at 13:00"),
        (local_open.dt.weekday() > 5).sum().alias("weekend session"),
    ).row(0, named=True)
    bad = {name: count for name, count in problems.items() if count}
    if bad:
        raise CalendarError(f"{path}: {bad}")
    return cal
