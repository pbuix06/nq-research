"""Checking the vendor's continuous-contract series against per-contract data.

The study takes the front contract from the vendor's `NQ.v.0` series (DECISIONS D-013).
Two things must hold for that to be safe:

1. No look-ahead. On the day the series moves to a new contract, that choice must follow
   from earlier days. The vendor documents its rule as "the contract with the highest
   volume on the previous day". `check_roll_switches` tests every day, and every switch,
   against per-contract volume.
2. Same bars. A bar in the continuous series must be identical to that contract's own
   bar. `compare_series` tests every bar.

Days here are UTC calendar days, because the vendor's mapping changes at midnight UTC.
"""

from __future__ import annotations

from typing import Any

import polars as pl

_OHLCV = ("open", "high", "low", "close", "volume")


def daily_volume(contract_bars: pl.DataFrame) -> pl.DataFrame:
    """Volume per UTC day and contract: utc_date, instrument_id, symbol, volume."""
    return (
        contract_bars.group_by(pl.col("ts_open").dt.date().alias("utc_date"), "instrument_id", "symbol")
        .agg(pl.col("volume").sum())
        .sort("utc_date", "instrument_id")
    )


def leader_by_day(daily: pl.DataFrame) -> pl.DataFrame:
    """The highest-volume contract of each UTC day: utc_date, leader_id, leader_volume."""
    return (
        daily.sort("volume", "instrument_id", descending=[True, False])
        .group_by("utc_date", maintain_order=True)
        .agg(pl.col("instrument_id").first().alias("leader_id"), pl.col("volume").first().alias("leader_volume"))
        .sort("utc_date")
    )


def front_by_day(continuous_bars: pl.DataFrame) -> pl.DataFrame:
    """The contract the continuous series holds on each UTC day: utc_date, instrument_id, n_ids."""
    return (
        continuous_bars.group_by(pl.col("ts_open").dt.date().alias("utc_date"))
        .agg(pl.col("instrument_id").sort_by("ts_open").first(), pl.col("instrument_id").n_unique().alias("n_ids"))
        .sort("utc_date")
    )


def check_roll_switches(continuous_bars: pl.DataFrame, contract_bars: pl.DataFrame) -> dict[str, Any]:
    """Test the continuous series against the rule "yesterday's volume leader".

    For every UTC day: does the series hold the contract that led volume on the previous
    day with data? For every switch: did the new contract already out-trade the old one
    on the previous day (`knowable`), and how many days after it first led (`days_after_first_lead`)?
    A switch with `knowable` false would mean the vendor used the switch day's own volume.
    """
    symbols = dict(contract_bars.select("instrument_id", "symbol").unique().iter_rows())
    name = lambda i: symbols.get(i, f"id {i}")  # noqa: E731
    daily = daily_volume(contract_bars)
    volume = {(d, i): v for d, i, _, v in daily.iter_rows()}
    leaders = leader_by_day(daily).with_columns(
        pl.col("leader_id").shift(1).alias("previous_leader_id"), pl.col("utc_date").shift(1).alias("previous_date")
    )
    days = (
        front_by_day(continuous_bars)
        .join(leaders, on="utc_date", how="inner")
        .sort("utc_date")
        .with_columns(pl.col("instrument_id").shift(1).alias("previous_front_id"))
    )

    compared = days.filter(pl.col("previous_leader_id").is_not_null())
    off_rule = compared.filter(pl.col("instrument_id") != pl.col("previous_leader_id"))
    data_days = daily["utc_date"].unique().sort().to_list()

    switches = []
    switch_rows = days.filter(pl.col("previous_front_id").is_not_null() & (pl.col("instrument_id") != pl.col("previous_front_id")))
    for row in switch_rows.iter_rows(named=True):
        day, old, new, before = row["utc_date"], row["previous_front_id"], row["instrument_id"], row["previous_date"]
        old_volume, new_volume = volume.get((before, old), 0), volume.get((before, new), 0)
        earlier = [d for d in data_days if d < day]
        first_lead = next((d for d in earlier[-30:] if volume.get((d, new), 0) > volume.get((d, old), 0)), None)
        switches.append(
            {
                "utc_date": day.isoformat(),
                "from": name(old),
                "to": name(new),
                "previous_day": before.isoformat() if before else None,
                "previous_day_volume_from": old_volume,
                "previous_day_volume_to": new_volume,
                "knowable": new_volume > old_volume,
                "first_day_new_contract_led": first_lead.isoformat() if first_lead else None,
                "days_after_first_lead": len([d for d in earlier if d >= first_lead]) if first_lead else None,
            }
        )
    return {
        "first_day": days["utc_date"].min().isoformat(),
        "last_day": days["utc_date"].max().isoformat(),
        "n_days_compared": compared.height,
        "n_days_on_rule": compared.height - off_rule.height,
        "days_off_rule": [
            {"utc_date": r["utc_date"].isoformat(), "held": name(r["instrument_id"]), "previous_day_leader": name(r["previous_leader_id"])}
            for r in off_rule.iter_rows(named=True)
        ],
        "n_days_with_two_contracts": int((days["n_ids"] > 1).sum()),
        "n_switches": len(switches),
        "n_switches_knowable": sum(1 for s in switches if s["knowable"]),
        "switches": switches,
    }


def compare_series(continuous_bars: pl.DataFrame, contract_bars: pl.DataFrame) -> dict[str, Any]:
    """Compare every continuous bar with the same contract's own bar at the same minute.

    Only the overlap of the two series in time is compared.
    """
    start = max(continuous_bars["ts_open"].min(), contract_bars["ts_open"].min())
    end = min(continuous_bars["ts_open"].max(), contract_bars["ts_open"].max())
    left = continuous_bars.filter(pl.col("ts_open").is_between(start, end, closed="both"))
    joined = left.join(
        contract_bars.select("instrument_id", "ts_open", *_OHLCV), on=["instrument_id", "ts_open"], how="left", suffix="_contract"
    )
    missing = joined.filter(pl.col("close_contract").is_null())
    differs = pl.any_horizontal([pl.col(c) != pl.col(f"{c}_contract") for c in _OHLCV])
    different = joined.filter(pl.col("close_contract").is_not_null() & differs)
    return {
        "first_bar": start.isoformat(),
        "last_bar": end.isoformat(),
        "n_bars_compared": left.height,
        "n_identical": left.height - missing.height - different.height,
        "n_missing_in_contract_data": missing.height,
        "n_different": different.height,
        "examples_missing": [t.isoformat() for t in missing["ts_open"].head(10).to_list()],
        "examples_different": [t.isoformat() for t in different["ts_open"].head(10).to_list()],
    }
