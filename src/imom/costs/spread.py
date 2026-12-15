"""What crossing the spread cost, measured from the trade-and-quote records.

One table: for every cash session and every half-hour of it, how wide the quote was and
what the contracts that traded paid relative to the midpoint.

The unit is the order: all records that share a timestamp and an initiating side. One
order can fill at several prices; each price is its own record, and all of them carry
the quote from before the order arrived (see `imom.data.validate_quotes`). Counting
records instead would count a ten-level sweep ten times.

Columns, one row per session and half-hour
    session_date, bucket_start (UTC), bucket (New York clock, "09:30" ... "15:30")
    n_records, volume          every record of the half-hour, usable or not
    n_orders                   orders with a stated side and a quote with bid below ask
    spread_ticks_mean, spread_ticks_median
                               the quote's width just before each order, in ticks
    n_orders_spread_1tick, n_orders_spread_3plus
    n_seconds, spread_ticks_by_second
                               the same width, but one observation per clock second: the
                               quote before the first order of that second. Orders bunch
                               when the market is busy; this weights every second alike.
    paid_ticks_vw              distance from the midpoint to the fill price, in ticks,
                               averaged over every contract traded. A one-lot order pays
                               half the spread; larger orders that sweep pay more.
    n_orders_through_touch     orders with at least one fill beyond the best quote
    touch_size_median          contracts shown at the best quote on the side the order took

What this is not: the cost of the study's own orders. A stop order that triggers in a fast
move fills later and worse than the standing quote suggests. That is measured at the
historical breaks in the cost-floor readout (R2), not here.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import polars as pl

from imom.data import SealGuard, load_quotes, read_build, sha256_file
from imom.ledger import git_state

BUCKET_COLUMNS = (
    "bucket_start", "bucket", "n_records", "volume", "n_orders",
    "spread_ticks_mean", "spread_ticks_median", "n_orders_spread_1tick", "n_orders_spread_3plus",
    "n_seconds", "spread_ticks_by_second", "paid_ticks_vw", "n_orders_through_touch", "touch_size_median",
)
COST_TABLE_NAME = "spread_by_half_hour.parquet"
COST_BUILD_NAME = "_build.json"
_NEW_YORK = "America/New_York"
_EPS = 1e-6


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def bucket_costs(quotes: pl.DataFrame, *, rth_open_ts: datetime, tick: float, bucket_minutes: int = 30) -> pl.DataFrame:
    """Spread and crossing cost per half-hour of one cash session.

    `quotes` holds that session's cash-hours records. Buckets are counted from the open.
    A half-hour without any record has no row.
    """
    width = timedelta(minutes=bucket_minutes)
    index = ((pl.col("ts_event") - pl.lit(rth_open_ts)).dt.total_minutes() // bucket_minutes).cast(pl.Int32)
    quotes = quotes.with_columns(index.alias("b"))
    everything = quotes.group_by("b").agg(pl.len().alias("n_records"), pl.col("size").sum().alias("volume"))

    bid, ask, price, side, size = pl.col("bid_px"), pl.col("ask_px"), pl.col("price"), pl.col("side"), pl.col("size")
    mid = (bid + ask) / 2
    usable = quotes.filter(side.is_in(["B", "S"]) & (bid < ask)).with_columns(
        ((ask - bid) / tick).alias("spread"),
        (pl.when(side == "B").then(price - mid).otherwise(mid - price) / tick).alias("paid"),
        (pl.when(side == "B").then(price - ask).otherwise(bid - price) / tick).alias("beyond"),
        pl.when(side == "B").then(pl.col("ask_sz")).otherwise(pl.col("bid_sz")).alias("touch_size"),
    )
    orders = usable.group_by("b", "ts_event", "side").agg(
        pl.col("spread").first(),
        pl.col("touch_size").first(),
        (pl.col("beyond").max() > _EPS).alias("through"),
    )
    by_order = orders.group_by("b").agg(
        pl.len().alias("n_orders"),
        pl.col("spread").mean().alias("spread_ticks_mean"),
        pl.col("spread").median().alias("spread_ticks_median"),
        ((pl.col("spread") - 1).abs() <= _EPS).sum().alias("n_orders_spread_1tick"),
        (pl.col("spread") >= 3 - _EPS).sum().alias("n_orders_spread_3plus"),
        pl.col("through").sum().alias("n_orders_through_touch"),
        pl.col("touch_size").median().alias("touch_size_median"),
    )
    by_second = (
        orders.sort("ts_event")
        .group_by("b", pl.col("ts_event").dt.truncate("1s").alias("second"), maintain_order=True)
        .agg(pl.col("spread").first())
        .group_by("b")
        .agg(pl.len().alias("n_seconds"), pl.col("spread").mean().alias("spread_ticks_by_second"))
    )
    by_contract = usable.group_by("b").agg(((pl.col("paid") * size).sum() / size.sum()).alias("paid_ticks_vw"))

    start = (pl.lit(rth_open_ts) + pl.col("b") * pl.lit(width)).cast(pl.Datetime("ns", "UTC"))
    return (
        everything.join(by_order, on="b", how="left")
        .join(by_second, on="b", how="left")
        .join(by_contract, on="b", how="left")
        .with_columns(pl.col("n_orders", "n_orders_spread_1tick", "n_orders_spread_3plus", "n_seconds", "n_orders_through_touch").fill_null(0))
        .sort("b")
        .with_columns(start.alias("bucket_start"))
        .with_columns(pl.col("bucket_start").dt.convert_time_zone(_NEW_YORK).dt.strftime("%H:%M").alias("bucket"))
        .select(BUCKET_COLUMNS)
    )


def summarise_buckets(table: pl.DataFrame) -> pl.DataFrame:
    """One row per half-hour across sessions. Pass full sessions only; early closes end at 13:00.

    Medians and 90th percentiles are taken across sessions, so one wild day cannot move
    them. The shares pool every order of every session.
    """
    return (
        table.group_by("bucket")
        .agg(
            pl.len().alias("n_sessions"),
            pl.col("n_orders").median().alias("orders_per_session"),
            pl.col("spread_ticks_mean").median().alias("spread_ticks"),
            pl.col("spread_ticks_mean").quantile(0.9, interpolation="linear").alias("spread_ticks_p90"),
            pl.col("spread_ticks_by_second").median().alias("spread_ticks_by_second"),
            pl.col("spread_ticks_by_second").quantile(0.9, interpolation="linear").alias("spread_ticks_by_second_p90"),
            pl.col("spread_ticks_by_second").max().alias("spread_ticks_by_second_max"),
            (pl.col("n_orders_spread_1tick").sum() / pl.col("n_orders").sum()).alias("share_orders_spread_1tick"),
            (pl.col("n_orders_spread_3plus").sum() / pl.col("n_orders").sum()).alias("share_orders_spread_3plus"),
            (pl.col("n_orders_through_touch").sum() / pl.col("n_orders").sum()).alias("share_orders_through_touch"),
            pl.col("paid_ticks_vw").median().alias("paid_ticks_vw"),
            pl.col("touch_size_median").median().alias("touch_size"),
        )
        .sort("bucket")
    )


def build_cost_table(
    root: str,
    *,
    tick: float,
    guard: SealGuard,
    data_root: str | Path,
    sessions: pl.DataFrame,
    repo_root: str | Path | None = None,
    clock: Callable[[], datetime] = _utc_now,
) -> dict[str, Any]:
    """Measure every cash session that has quotes; write the table and its report.

    Output: data/curated/cost_tables/<root>/spread_by_half_hour.parquet and _build.json.
    No session is left out of the table. The summary in the report uses full sessions only.
    """
    data_root = Path(data_root)
    quotes_folder = data_root / "curated" / "quotes_l1" / root
    build = read_build(quotes_folder)
    days = sorted(build["files"])
    wanted = sessions.filter(
        pl.col("session_date").is_between(date.fromisoformat(days[0]), date.fromisoformat(days[-1]), closed="both")
        & pl.col("session_date").cast(pl.String).is_in(days)
    ).sort("session_date")
    if wanted.height == 0:
        raise ValueError(f"no cash session with quotes for {root}")

    parts: list[pl.DataFrame] = []
    for s in wanted.iter_rows(named=True):
        day = s["session_date"]
        quotes = (
            load_quotes(root, day, day, purpose="dev", guard=guard, data_root=data_root)
            .filter((pl.col("ts_event") >= s["rth_open_ts"]) & (pl.col("ts_event") < s["rth_close_ts"]))
            .collect()
        )
        parts.append(
            bucket_costs(quotes, rth_open_ts=s["rth_open_ts"], tick=tick).select(
                pl.lit(root).alias("root"),
                pl.lit(day).alias("session_date"),
                pl.lit(s["is_early_close"]).alias("is_early_close"),
                pl.lit(s["is_roll_switch"]).alias("is_roll_switch"),
                pl.all(),
            )
        )
    table = pl.concat(parts)
    folder = data_root / "curated" / "cost_tables" / root
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / COST_TABLE_NAME
    table.write_parquet(path, compression="zstd")

    full = table.filter(~pl.col("is_early_close"))
    orders = full["n_orders"].sum()
    state = git_state(repo_root) if repo_root is not None else None
    report: dict[str, Any] = {
        "table": "spread_by_half_hour",
        "root": root,
        "tick": tick,
        "bucket_minutes": 30,
        "quotes_source_manifest_hash": build["source_manifest_hash"],
        "quotes_build_sha256": sha256_file(quotes_folder / "_build.json"),
        "built_at": clock().astimezone(timezone.utc).isoformat(timespec="seconds"),
        "code_commit": state.commit if state else None,
        "code_dirty": state.dirty if state else None,
        "first_session": wanted["session_date"].min().isoformat(),
        "last_session": wanted["session_date"].max().isoformat(),
        "n_sessions": wanted.height,
        "n_full_sessions": wanted.filter(~pl.col("is_early_close")).height,
        "rows": table.height,
        "file": {"path": path.name, "bytes": path.stat().st_size, "sha256": sha256_file(path)},
        "pooled_full_sessions": {
            "n_orders": int(orders),
            "spread_ticks_at_orders": (full["spread_ticks_mean"] * full["n_orders"]).sum() / orders,
            "spread_ticks_by_second": (full["spread_ticks_by_second"] * full["n_seconds"]).sum() / full["n_seconds"].sum(),
            "share_orders_spread_1tick": full["n_orders_spread_1tick"].sum() / orders,
            "share_orders_spread_3plus": full["n_orders_spread_3plus"].sum() / orders,
            "share_orders_through_touch": full["n_orders_through_touch"].sum() / orders,
        },
        "summary_full_sessions": summarise_buckets(full).to_dicts(),
    }
    (folder / COST_BUILD_NAME).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report
