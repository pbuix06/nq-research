"""Integrity checks on the trade-and-quote records, one cash session at a time.

Three questions, each answered with counts:

1. Are the quotes sane? The bid should be below the ask, prices should sit on the tick
   grid, and an order should start filling at or next to the quote that stood before it.
2. Is the initiating side there, and does it mean what we think? A buyer-initiated
   trade should print at the ask, a seller-initiated one at the bid.
3. Are these the same trades the one-minute bars were made from? The legacy files do
   not say which contract a record belongs to, so each minute's traded volume and its
   highest and lowest trade price are compared with the bar of that minute. Two
   different contracts would differ in price by tens of points all day.

Records and orders
    One incoming order can fill at several prices. The exchange reports each price as
    its own record, all with the same timestamp, and every one of them carries the
    quote from before the order arrived. So a record deep in such a sweep is far from
    "its" quote by construction. The unit that must sit at the quote is the order: all
    records sharing a timestamp and a side, judged by their best-priced fill. Both
    counts are kept; only the order-level one is an acceptance line.

Open data only: the checks read prices, so they run on the development window with
purpose "dev". Nothing is fixed here; a failing session is listed for the owner.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import polars as pl

from imom.ledger import git_state

from .curate import read_build
from .seal import SealGuard
from .store import load_bars, load_quotes

QUOTE_VALIDATION_NAME = "_validation.json"
QUOTE_COUNTS = (
    "n_records",
    "n_missing_quote",  # bid or ask is null
    "n_crossed",  # bid above ask
    "n_locked",  # bid equal to ask
    "n_off_tick",  # trade price, bid or ask not a multiple of the tick
    "n_far_from_quote",  # records more than one tick outside the quote; mostly later fills of a sweep
    "n_beyond_touch",  # records at a worse price than the touch on their side
    "n_orders",  # groups of records sharing a timestamp and a stated side
    "n_orders_at_touch",  # best-priced fill exactly at the ask (buyer) or the bid (seller)
    "n_orders_far",  # best-priced fill more than one tick worse than that
    "n_no_side",  # initiating side not stated
    "n_buy",
    "n_buy_at_ask",
    "n_sell",
    "n_sell_at_bid",
    "quote_volume",  # contracts, summed over the records
    "bar_volume",  # contracts, summed over the one-minute bars
    "n_minutes_bars",
    "n_minutes_quotes",
    "n_minutes_only_in_bars",
    "n_minutes_only_in_quotes",
    "n_minutes_volume_differs",
    "n_minutes_range_differs",  # highest or lowest trade price differs from the bar's high or low
)
_EPS = 1e-6


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _off_grid(column: str, tick: float) -> pl.Expr:
    steps = pl.col(column) / tick
    return ((steps - steps.round()).abs() > _EPS).fill_null(False)


def check_quote_session(quotes: pl.DataFrame, bars: pl.DataFrame, *, tick: float) -> dict[str, int]:
    """Counts for one cash session. `quotes` and `bars` hold that session's cash hours only."""
    bid, ask, price, side = pl.col("bid_px"), pl.col("ask_px"), pl.col("price"), pl.col("side")
    both = bid.is_not_null() & ask.is_not_null()
    counts = quotes.select(
        pl.len().alias("n_records"),
        (~both).sum().alias("n_missing_quote"),
        (both & (bid > ask)).sum().alias("n_crossed"),
        (both & (bid == ask)).sum().alias("n_locked"),
        (_off_grid("price", tick) | _off_grid("bid_px", tick) | _off_grid("ask_px", tick)).sum().alias("n_off_tick"),
        (both & ((price < bid - tick - _EPS) | (price > ask + tick + _EPS))).sum().alias("n_far_from_quote"),
        (~side.is_in(["B", "S"])).sum().alias("n_no_side"),
        (side == "B").sum().alias("n_buy"),
        ((side == "B") & (price == ask)).sum().alias("n_buy_at_ask"),
        (side == "S").sum().alias("n_sell"),
        ((side == "S") & (price == bid)).sum().alias("n_sell_at_bid"),
        pl.col("size").sum().alias("quote_volume"),
    ).row(0, named=True)

    beyond = pl.when(side == "B").then(price - ask).otherwise(bid - price) / tick  # ticks worse than the touch
    sided = quotes.filter(side.is_in(["B", "S"]) & both).with_columns(beyond.alias("beyond"))
    orders = sided.group_by("ts_event", "side").agg(pl.col("beyond").min().alias("best"))
    order_counts = {
        "n_beyond_touch": sided.select((pl.col("beyond") > _EPS).sum()).item(),
        "n_orders": orders.height,
        "n_orders_at_touch": orders.select((pl.col("best").abs() <= _EPS).sum()).item(),
        "n_orders_far": orders.select((pl.col("best") > 1 + _EPS).sum()).item(),
    }

    by_minute = quotes.group_by(pl.col("ts_event").dt.truncate("1m").alias("ts_open")).agg(
        pl.col("size").sum().alias("volume_q"), price.max().alias("high_q"), price.min().alias("low_q")
    )
    joined = bars.select("ts_open", "high", "low", "volume").join(by_minute, on="ts_open", how="full", coalesce=True)
    in_both = pl.col("volume").is_not_null() & pl.col("volume_q").is_not_null()
    minutes = joined.select(
        pl.col("volume").is_not_null().sum().alias("n_minutes_bars"),
        pl.col("volume_q").is_not_null().sum().alias("n_minutes_quotes"),
        (pl.col("volume").is_not_null() & pl.col("volume_q").is_null()).sum().alias("n_minutes_only_in_bars"),
        (pl.col("volume").is_null() & pl.col("volume_q").is_not_null()).sum().alias("n_minutes_only_in_quotes"),
        (in_both & (pl.col("volume") != pl.col("volume_q"))).sum().alias("n_minutes_volume_differs"),
        (in_both & ((pl.col("high") != pl.col("high_q")) | (pl.col("low") != pl.col("low_q")))).sum().alias("n_minutes_range_differs"),
        pl.col("volume").sum().alias("bar_volume"),
    ).row(0, named=True)
    merged = {**counts, **order_counts, **minutes}
    return {name: int(merged[name] or 0) for name in QUOTE_COUNTS}


def _problems(row: dict[str, Any], *, min_share: float, max_volume_gap: float) -> list[str]:
    """Which acceptance lines a session misses. Thresholds are the spec's (tests 14 and 15)."""
    n = row["n_records"]
    if n == 0:
        return ["no records in cash hours"]
    out = []
    if 1 - (row["n_crossed"] + row["n_missing_quote"]) / n < min_share:
        out.append("bid above ask or quote missing")
    if row["n_orders"] and 1 - row["n_orders_far"] / row["n_orders"] < min_share:
        out.append("orders starting away from the quote")
    if 1 - row["n_no_side"] / n < min_share:
        out.append("side not stated")
    if row["n_off_tick"]:
        out.append("prices off the tick grid")
    if row["bar_volume"] == 0 or abs(row["quote_volume"] / row["bar_volume"] - 1) > max_volume_gap:
        out.append("volume differs from the bars")
    if row["n_minutes_range_differs"] or row["n_minutes_only_in_bars"] or row["n_minutes_only_in_quotes"]:
        out.append("minutes differ from the bars")
    return out


def validate_quotes(
    root: str,
    *,
    tick: float,
    guard: SealGuard,
    data_root: str | Path,
    sessions: pl.DataFrame,
    repo_root: str | Path | None = None,
    min_share: float = 0.9999,
    max_volume_gap: float = 0.01,
    clock: Callable[[], datetime] = _utc_now,
) -> dict[str, Any]:
    """Check every cash session that has a quote file and write `_validation.json`.

    `sessions` is the sessions table of the same root. Sessions inside the quotes' date
    range that have no quote file are listed, not skipped.
    """
    data_root = Path(data_root)
    folder = data_root / "curated" / "quotes_l1" / root
    build = read_build(folder)
    days = sorted(build["files"])
    first, last_built = date.fromisoformat(days[0]), date.fromisoformat(days[-1])
    wanted = sessions.filter(pl.col("session_date").is_between(first, last_built, closed="both")).sort("session_date")
    if wanted.height == 0:
        raise ValueError(f"no cash session between {first} and {last_built}")
    last = wanted["session_date"].max()

    bars = load_bars(root, first, last, purpose="dev", guard=guard, data_root=data_root).select(
        "ts_open", "high", "low", "volume"
    ).collect()
    rows: list[dict[str, Any]] = []
    without_file: list[str] = []
    for s in wanted.iter_rows(named=True):
        day, open_ts, close_ts = s["session_date"], s["rth_open_ts"], s["rth_close_ts"]
        if day.isoformat() not in build["files"]:
            without_file.append(day.isoformat())
            continue
        quotes = (
            load_quotes(root, day, day, purpose="dev", guard=guard, data_root=data_root)
            .filter((pl.col("ts_event") >= open_ts) & (pl.col("ts_event") < close_ts))
            .collect()
        )
        session_bars = bars.filter((pl.col("ts_open") >= open_ts) & (pl.col("ts_open") < close_ts))
        counts = check_quote_session(quotes, session_bars, tick=tick)
        row = {"session_date": day.isoformat(), "is_early_close": s["is_early_close"], "is_roll_switch": s["is_roll_switch"], **counts}
        row["problems"] = _problems(row, min_share=min_share, max_volume_gap=max_volume_gap)
        rows.append(row)

    totals = {name: sum(r[name] for r in rows) for name in QUOTE_COUNTS}
    n = totals["n_records"]
    shares = {
        "bid_below_or_at_ask": 1 - (totals["n_crossed"] + totals["n_missing_quote"]) / n,
        "records_within_one_tick_of_quote": 1 - totals["n_far_from_quote"] / n,
        "records_at_or_inside_touch": 1 - totals["n_beyond_touch"] / n,
        "orders_starting_at_touch": totals["n_orders_at_touch"] / totals["n_orders"],
        "orders_starting_within_one_tick": 1 - totals["n_orders_far"] / totals["n_orders"],
        "side_stated": 1 - totals["n_no_side"] / n,
        "buys_at_ask": totals["n_buy_at_ask"] / totals["n_buy"],
        "sells_at_bid": totals["n_sell_at_bid"] / totals["n_sell"],
        "quote_volume_over_bar_volume": totals["quote_volume"] / totals["bar_volume"],
    }
    state = git_state(repo_root) if repo_root is not None else None
    report: dict[str, Any] = {
        "table": "quotes_l1",
        "root": root,
        "tick": tick,
        "quotes_source_manifest_hash": build["source_manifest_hash"],
        "built_at": clock().astimezone(timezone.utc).isoformat(timespec="seconds"),
        "code_commit": state.commit if state else None,
        "code_dirty": state.dirty if state else None,
        "thresholds": {"min_share": min_share, "max_volume_gap": max_volume_gap},
        "first_session": rows[0]["session_date"] if rows else None,
        "last_session": rows[-1]["session_date"] if rows else None,
        "n_sessions": len(rows),
        "sessions_without_quote_file": without_file,
        "totals": totals,
        "shares": shares,
        "sessions_with_problems": [
            {"session_date": r["session_date"], "problems": r["problems"]} for r in rows if r["problems"]
        ],
        "sessions": rows,
    }
    (folder / QUOTE_VALIDATION_NAME).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report
