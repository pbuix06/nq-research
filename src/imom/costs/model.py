"""Cost models: what is charged against an idealised fill, in ticks and in fees.

The bar fill model fills a market order at a bar's close and a stop at its level, as if
there were no spread. A cost model puts the spread back. Each one answers a single
question per order: how many ticks worse than the idealised price does this side cost?

`TickFloor`       the spec's floor: half a tick per side for crossing a one-tick spread,
                  and one further tick when the order is a stop. A round trip that enters
                  on a stop pays 2 ticks; one that enters and exits at the market pays 1.
`MeasuredSpread`  half the quoted spread measured for the half-hour the order falls in
                  (docs/COSTS.md), plus an allowance for stops. Which column of the
                  measurement is used, and the stop allowance, are the owner's choices and
                  have no default here.

`TradeCosts` adds the fee table and turns everything into index points per contract.
Neither model is the cost of a real stop order in a fast market. That is measured at the
historical breaks with quotes (fill model b, readout R2).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, datetime
from typing import Any, Literal, Protocol
from zoneinfo import ZoneInfo

from imom.core import Instrument

from .fees import FeeSchedule

OrderKind = Literal["market", "stop"]
_NEW_YORK = ZoneInfo("America/New_York")


class SlippageModel(Protocol):
    name: str

    def ticks(self, kind: OrderKind, ts_ns: int) -> float:
        """Ticks worse than the idealised fill price, one side, for an order of this kind at this time."""


def _check_kind(kind: str) -> None:
    if kind not in ("market", "stop"):
        raise ValueError(f"no cost defined for a {kind!r} order")


class TickFloor:
    name = "tick floor"

    def __init__(self, *, half_spread_ticks: float = 0.5, stop_extra_ticks: float = 1.0) -> None:
        self.half_spread_ticks = half_spread_ticks
        self.stop_extra_ticks = stop_extra_ticks

    def ticks(self, kind: OrderKind, ts_ns: int) -> float:
        _check_kind(kind)
        return self.half_spread_ticks + (self.stop_extra_ticks if kind == "stop" else 0.0)


class MeasuredSpread:
    """Half the measured spread of the half-hour an order falls in.

    `summary` is the per-half-hour summary of the spread table: rows with `bucket`
    ("09:30" ... "15:30", New York clock) and the chosen `column`, in ticks. An order
    stamped at or after the end of the last half-hour, such as an exit at 16:00:00, uses
    the last half-hour. An order before the first half-hour has no measurement.
    """

    name = "measured spread"

    def __init__(self, summary: Iterable[Mapping[str, Any]], *, column: str, stop_extra_ticks: float) -> None:
        self.column = column
        self.stop_extra_ticks = stop_extra_ticks
        self._spread: dict[str, float] = {}
        for row in summary:
            if column not in row or row[column] is None:
                raise ValueError(f"the spread summary has no {column!r} for {row.get('bucket')}")
            self._spread[str(row["bucket"])] = float(row[column])
        if not self._spread:
            raise ValueError("the spread summary is empty")
        self._buckets = sorted(self._spread)

    @staticmethod
    def bucket_of(ts_ns: int) -> str:
        local = datetime.fromtimestamp(ts_ns // 1_000_000_000, tz=_NEW_YORK)
        return f"{local.hour:02d}:{30 if local.minute >= 30 else 0:02d}"

    def spread_ticks(self, ts_ns: int) -> float:
        bucket = self.bucket_of(ts_ns)
        if bucket < self._buckets[0]:
            raise ValueError(f"no spread was measured before {self._buckets[0]} New York; asked for {bucket}")
        return self._spread[bucket if bucket in self._spread else max(b for b in self._buckets if b <= bucket)]

    def ticks(self, kind: OrderKind, ts_ns: int) -> float:
        _check_kind(kind)
        return self.spread_ticks(ts_ns) / 2 + (self.stop_extra_ticks if kind == "stop" else 0.0)


class TradeCosts:
    """Spread and fees of one contract, in index points."""

    def __init__(self, instrument: Instrument, fees: FeeSchedule, slippage: SlippageModel) -> None:
        self.instrument = instrument
        self.fee_schedule = fees
        self.slippage = slippage

    def fees(self, root: str, qty: int, on: date) -> float:
        """US dollars, one side. The `CostModel` call of the spec."""
        return self.fee_schedule.fees(root, qty, on)

    def fee_points(self, on: date) -> float:
        """One side's fees for one contract, expressed in index points."""
        return self.fee_schedule.fees(self.instrument.root, 1, on) / self.instrument.multiplier

    def slippage_points(self, kind: OrderKind, ts_ns: int) -> float:
        return self.slippage.ticks(kind, ts_ns) * self.instrument.tick_size

    def side_points(self, kind: OrderKind, ts_ns: int, on: date) -> float:
        return self.slippage_points(kind, ts_ns) + self.fee_points(on)

    def round_trip_points(self, *, entry: OrderKind, entry_ts: int, exit: OrderKind, exit_ts: int, on: date) -> float:
        """Everything one contract pays to get in and out, in index points."""
        return self.side_points(entry, entry_ts, on) + self.side_points(exit, exit_ts, on)
