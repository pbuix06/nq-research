"""From fills to trades, and the account that checks them (task C9).

A trade is one round trip: an entry fill and the exit fill that brings the position back
to zero. Each is priced three ways:

    points   per contract: gross = (exit - entry) x direction; cost = spread charge + fees
    dollars  for the whole trade
    range units, points divided by the session's range unit (null when there is none)

The spread charge comes from a cost model in ticks per side (`imom.costs`); with no cost
model it is zero and the table says so in `cost_model`. Fees are the ones the fill model
put on each fill.

`account` adds up the same run a second way, fill by fill, without pairing anything:
what was paid for contracts bought, received for contracts sold, fees and spread charges.
With every position closed, that cash change must equal the trades' summed net result.
`check_accounting` asserts both identities of the spec: net = gross - cost for every
trade, and summed trade result = change in equity.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

import polars as pl

from imom.core import FeatureMissingError, Instrument
from imom.costs import SlippageModel
from imom.features import RANGE_UNIT, FeatureBook

from .engine import SessionRun

TRADE_COLUMNS = (
    "run_id", "root", "session_date", "side", "qty",
    "entry_ts", "entry_px", "entry_kind", "exit_ts", "exit_px", "exit_kind",
    "fill_model", "cost_model", "gapped", "forced_exit", "range_unit",
    "gross_points", "slippage_points", "fee_points", "cost_points", "net_points",
    "gross_usd", "cost_usd", "net_usd",
    "gross_ru", "cost_ru", "net_ru",
)
_STAMP = pl.Datetime("ns", "UTC")
_SCHEMA = {
    "run_id": pl.String, "root": pl.String, "session_date": pl.Date, "side": pl.String, "qty": pl.Int64,
    "entry_ts": pl.Int64, "entry_px": pl.Float64, "entry_kind": pl.String,
    "exit_ts": pl.Int64, "exit_px": pl.Float64, "exit_kind": pl.String,
    "fill_model": pl.String, "cost_model": pl.String, "gapped": pl.Boolean, "forced_exit": pl.Boolean, "range_unit": pl.Float64,
    **{c: pl.Float64 for c in TRADE_COLUMNS[16:]},
}


class AccountingError(AssertionError):
    """The trades and the fill-by-fill account disagree. Always a bug in the engine or the pairing."""


def _slip_ticks(slippage: SlippageModel | None, kind: str, ts: int) -> float:
    return 0.0 if slippage is None else slippage.ticks(kind, ts)


def build_trades(
    runs: Sequence[SessionRun],
    *,
    run_id: str,
    instrument: Instrument,
    slippage: SlippageModel | None = None,
    features: FeatureBook | None = None,
    open_ns: dict | None = None,
) -> pl.DataFrame:
    """One row per round trip. `open_ns` maps a session date to its open, the moment the range unit is read."""
    rows: list[dict[str, Any]] = []
    for result in runs:
        held, entry = 0, None
        for fill in result.fills:
            before, held = held, held + fill.signed_qty
            if before == 0:
                entry = fill
                continue
            if held != 0 or fill.qty != entry.qty:
                raise NotImplementedError(f"{result.session_date}: adding to or partly closing a position is not supported")
            direction = 1 if entry.side == "buy" else -1
            qty = entry.qty
            slip_ticks = _slip_ticks(slippage, entry.kind, entry.ts) + _slip_ticks(slippage, fill.kind, fill.ts)
            gross = (fill.px - entry.px) * direction
            slip = slip_ticks * instrument.tick_size
            fee = (entry.fee_usd + fill.fee_usd) / (instrument.multiplier * qty)
            unit = None
            if features is not None:
                when = (open_ns or {}).get(result.session_date, entry.ts)
                try:
                    unit = features.get(result.session_date, RANGE_UNIT, when)
                except FeatureMissingError:
                    unit = None
            dollars = instrument.multiplier * qty
            rows.append(
                {
                    "run_id": run_id, "root": instrument.root, "session_date": result.session_date,
                    "side": "long" if direction == 1 else "short", "qty": qty,
                    "entry_ts": entry.ts, "entry_px": entry.px, "entry_kind": entry.kind,
                    "exit_ts": fill.ts, "exit_px": fill.px, "exit_kind": fill.kind,
                    "fill_model": entry.model, "cost_model": "none" if slippage is None else slippage.name,
                    "gapped": entry.gapped, "forced_exit": result.forced_exit, "range_unit": unit,
                    "gross_points": gross, "slippage_points": slip, "fee_points": fee,
                    "cost_points": slip + fee, "net_points": gross - slip - fee,
                    "gross_usd": gross * dollars, "cost_usd": (slip + fee) * dollars, "net_usd": (gross - slip - fee) * dollars,
                    "gross_ru": None if unit is None else gross / unit,
                    "cost_ru": None if unit is None else (slip + fee) / unit,
                    "net_ru": None if unit is None else (gross - slip - fee) / unit,
                }
            )
            entry = None
        if held != 0:
            raise AccountingError(f"{result.session_date}: the session ended with an open position")
    table = pl.DataFrame(rows, schema=_SCHEMA) if rows else pl.DataFrame(schema=_SCHEMA)
    return table.with_columns(
        pl.from_epoch("entry_ts", time_unit="ns").dt.replace_time_zone("UTC").cast(_STAMP),
        pl.from_epoch("exit_ts", time_unit="ns").dt.replace_time_zone("UTC").cast(_STAMP),
    ).select(TRADE_COLUMNS)


def account(runs: Sequence[SessionRun], *, instrument: Instrument, slippage: SlippageModel | None = None) -> dict[str, float]:
    """The run's cash, fill by fill. Nothing is paired; this path knows nothing about trades."""
    traded, fees, spread = [], [], []
    position = 0
    for result in runs:
        for fill in result.fills:
            traded.append(-fill.signed_qty * fill.px * instrument.multiplier)  # buying pays, selling receives
            fees.append(fill.fee_usd)
            spread.append(_slip_ticks(slippage, fill.kind, fill.ts) * instrument.tick_value * fill.qty)
            position += fill.signed_qty
    # fsum: the prices are large and nearly cancel, so the order of addition must not matter.
    return {
        "n_fills": len(traded),
        "open_position": position,
        "traded_usd": math.fsum(traded),
        "fees_usd": math.fsum(fees),
        "spread_usd": math.fsum(spread),
        "equity_change_usd": math.fsum([*traded, *(-f for f in fees), *(-x for x in spread)]),
    }


def check_accounting(trades: pl.DataFrame, cash: dict[str, float], *, tolerance_usd: float = 1e-6) -> None:
    """Raise AccountingError unless both identities hold."""
    if cash["open_position"] != 0:
        raise AccountingError(f"the account ends with {cash['open_position']} contracts open")
    if 2 * trades.height != cash["n_fills"]:
        raise AccountingError(f"{cash['n_fills']} fills do not make {trades.height} round trips")
    worst = trades.select(
        (pl.col("net_points") - (pl.col("gross_points") - pl.col("cost_points"))).abs().max().alias("points"),
        (pl.col("net_usd") - (pl.col("gross_usd") - pl.col("cost_usd"))).abs().max().alias("usd"),
    ).row(0)
    if any(v is not None and v > 1e-9 for v in worst):
        raise AccountingError(f"net is not gross minus cost on some trade (largest gaps: {worst})")
    gap = abs(math.fsum(trades["net_usd"].to_list()) - cash["equity_change_usd"])
    if gap > tolerance_usd:
        raise AccountingError(f"summed trade result and change in equity differ by {gap:.9f} dollars")
