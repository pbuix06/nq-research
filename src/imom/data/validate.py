"""Integrity checks on curated bars.

Two kinds of check, both returning counts and flagged bars, never a series of returns:

`check_bars`    rules a bar must satisfy on its own: prices consistent with each other,
                on the tick grid and positive; volume present; timestamps on whole
                minutes and in order. A clean file scores zero on every line.

`screen_spikes` a screen, not a rule: bars whose move or wick is far larger than what was
                normal just before. Most are real (news, opens). The ones that jump and
                come straight back are the candidates for a bad print. Nothing is removed;
                the screen produces a list for a person to judge.

The checks may run on sealed data. They are how we learn whether the data can be trusted
before any hypothesis is tested on it, and their output cannot be turned into a test.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import polars as pl

from imom.ledger import git_state

from .curate import read_build
from .seal import SealGuard
from .store import _bar_files

VALIDATION_NAME = "_validation.json"
_PRICES = ("open", "high", "low", "close")
CHECKS = (
    "ohlc_inconsistent",
    "off_tick_grid",
    "non_positive_price",
    "zero_volume",
    "not_on_whole_minute",
    "out_of_order",
)


def check_bars(bars: pl.DataFrame, *, tick: float) -> dict[str, int]:
    """Count the bars that break each rule. `bars` must be sorted by ts_open."""
    body_low = pl.min_horizontal("open", "close")
    body_high = pl.max_horizontal("open", "close")
    steps = [pl.col(name) / tick for name in _PRICES]
    off_grid = pl.any_horizontal([(step - step.round()).abs() > 1e-6 for step in steps])
    counts = bars.select(
        pl.len().alias("rows"),
        ((pl.col("low") > body_low) | (pl.col("high") < body_high)).sum().alias("ohlc_inconsistent"),
        off_grid.sum().alias("off_tick_grid"),
        (pl.min_horizontal(_PRICES) <= 0).sum().alias("non_positive_price"),
        (pl.col("volume") == 0).sum().alias("zero_volume"),
        (pl.col("ts_open").dt.truncate("1m") != pl.col("ts_open")).sum().alias("not_on_whole_minute"),
        (pl.col("ts_open").diff().dt.total_nanoseconds() <= 0).sum().alias("out_of_order"),
    ).row(0, named=True)
    return {name: int(value) for name, value in counts.items()}


def screen_spikes(bars: pl.DataFrame, *, tick: float, threshold: float = 20.0, window: int = 1440) -> pl.DataFrame:
    """Flag bars whose move or wick exceeds `threshold` times the recent normal move.

    move    |close - previous close|, only when the previous bar is the same contract
            exactly one minute earlier (so session breaks and rolls are never compared)
    scale   median move over the previous `window` such pairs, at least one tick
    wick    how far the high or the low sticks out beyond the open-close body
    reverts the next minute's close is back within a quarter of the move from where
            the price started: the signature of an isolated print rather than news

    Returns ts_open, instrument_id, kind ("jump" or "wick"), ratio (move or wick over
    scale, unsigned) and reverts. Bars before the first full scale window are not screened.
    """
    one_minute = timedelta(minutes=1)
    ordered = bars.sort("ts_open").with_columns(
        (
            (pl.col("ts_open") - pl.col("ts_open").shift(1) == one_minute)
            & (pl.col("instrument_id") == pl.col("instrument_id").shift(1))
        ).alias("follows"),
        (
            (pl.col("ts_open").shift(-1) - pl.col("ts_open") == one_minute)
            & (pl.col("instrument_id").shift(-1) == pl.col("instrument_id"))
        ).alias("followed"),
        pl.col("close").shift(1).alias("previous_close"),
        pl.col("close").shift(-1).alias("next_close"),
    )
    pairs = ordered.filter(pl.col("follows").fill_null(False)).with_columns(
        (pl.col("close") - pl.col("previous_close")).abs().alias("move"),
        pl.max_horizontal(
            pl.col("high") - pl.max_horizontal("open", "close"), pl.min_horizontal("open", "close") - pl.col("low")
        ).alias("wick"),
    )
    # Median of the `window` moves before this one. It stays null until a full window exists;
    # max_horizontal would skip a null and fall back to one tick, so the null is kept explicitly.
    typical = pl.col("move").rolling_median(window_size=window, min_samples=window).shift(1)
    scaled = pairs.with_columns(
        pl.when(typical.is_not_null()).then(pl.max_horizontal(typical, pl.lit(tick))).alias("scale")
    ).with_columns(
        (pl.col("move") / pl.col("scale")).alias("jump_ratio"),
        (pl.col("wick") / pl.col("scale")).alias("wick_ratio"),
    )
    flagged = scaled.filter((pl.col("jump_ratio") > threshold) | (pl.col("wick_ratio") > threshold))
    is_jump = pl.col("jump_ratio") >= pl.col("wick_ratio")
    return flagged.select(
        "ts_open",
        "instrument_id",
        pl.when(is_jump).then(pl.lit("jump")).otherwise(pl.lit("wick")).alias("kind"),
        pl.max_horizontal("jump_ratio", "wick_ratio").round(1).alias("ratio"),
        pl.when(is_jump)
        .then(pl.col("followed").fill_null(False) & ((pl.col("next_close") - pl.col("previous_close")).abs() <= 0.25 * pl.col("move")))
        .otherwise(True)  # a wick has, by construction, come back inside the same minute
        .alias("reverts"),
    )


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def validate_bars(
    root: str,
    *,
    tick: float,
    guard: SealGuard,
    data_root: str | Path,
    calendar: pl.DataFrame | None = None,
    repo_root: str | Path | None = None,
    threshold: float = 20.0,
    window: int = 1440,
    clock: Callable[[], datetime] = _utc_now,
) -> dict[str, Any]:
    """Run every check on the curated bars of one root and write `_validation.json`.

    With a session calendar, each flagged bar is also marked as inside or outside cash
    hours; the study only uses bars inside.
    """
    data_root = Path(data_root)
    folder = data_root / "curated" / "bars_1m" / root
    build = read_build(folder)
    start, end = date.fromisoformat(build["first_trade_date"]), date.fromisoformat(build["last_trade_date"])
    guard.authorize(root=root, start=start, end=end, purpose="integrity")
    bars = pl.read_parquet(_bar_files(root, start, end, data_root=data_root, verify=True)).sort("ts_open")

    year = pl.col("trade_date").dt.year()
    by_year = {
        str(y): check_bars(bars.filter(year == y), tick=tick) for y in bars.select(year.unique().sort()).to_series().to_list()
    }
    totals = check_bars(bars, tick=tick)

    spikes = screen_spikes(bars, tick=tick, threshold=threshold, window=window)
    if calendar is not None:
        local_date = pl.col("ts_open").dt.convert_time_zone("America/New_York").dt.date()
        spikes = (
            spikes.with_columns(local_date.alias("local_date"))
            .join(calendar.select("session_date", "rth_open_ts", "rth_close_ts"), left_on="local_date", right_on="session_date", how="left")
            .with_columns(
                ((pl.col("ts_open") >= pl.col("rth_open_ts")) & (pl.col("ts_open") < pl.col("rth_close_ts")))
                .fill_null(False)
                .alias("in_cash_session")
            )
            .drop("local_date", "rth_open_ts", "rth_close_ts")
        )
    else:
        spikes = spikes.with_columns(pl.lit(None, dtype=pl.Boolean).alias("in_cash_session"))

    state = git_state(repo_root) if repo_root is not None else None
    report: dict[str, Any] = {
        "table": "bars_1m",
        "root": root,
        "tick": tick,
        "bars_source_manifest_hash": build["source_manifest_hash"],
        "built_at": clock().astimezone(timezone.utc).isoformat(timespec="seconds"),
        "code_commit": state.commit if state else None,
        "code_dirty": state.dirty if state else None,
        "checks_total": totals,
        "checks_by_year": by_year,
        "screen": {"threshold": threshold, "window": window, "n_flagged": spikes.height},
        "flagged": [
            {
                "ts_open": row["ts_open"].isoformat(),
                "instrument_id": row["instrument_id"],
                "kind": row["kind"],
                "ratio": row["ratio"],
                "reverts": row["reverts"],
                "in_cash_session": row["in_cash_session"],
            }
            for row in spikes.sort("ts_open").iter_rows(named=True)
        ],
    }
    (folder / VALIDATION_NAME).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report
