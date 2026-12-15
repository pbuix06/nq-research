"""Fill model a: fills decided from one-minute bars alone (task C7).

It is the most favourable reading of a bar that is still consistent with it, and every
number it produces is therefore an upper bound on what an order could have got.

    market order   filled at the close of the bar that had just ended when the rule
                   decided: the spec's price P(t). No spread.
    stop order     triggered by the first later bar that trades strictly through its
                   level (a buy stop by a high above it, a sell stop by a low below it),
                   and filled exactly at the level. A bar that opens already beyond the
                   level could not have filled there; the fill is still booked at the
                   level and marked `gapped`, so that the quote-based model can be
                   compared with this one.
    a pair         of stops sharing an `oco` name: when one triggers alone it fills and
                   the others are cancelled. When two trigger in the same bar the bar
                   cannot say which came first. All orders of the pair are voided and
                   nothing fills: the rule's "a bar that breaks both sides voids the day".

A fill is stamped with the open of the bar it happened in. The instant inside the minute
is not known from bars. Fees come from the fee table; the spread is charged separately by
a cost model, not here.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal, Protocol

from imom.core import Bar, OrderSpec

MODEL_NAME = "a: bar, at the level"


class Fees(Protocol):
    def fees(self, root: str, qty: int, on: date) -> float: ...


@dataclass(frozen=True)
class Fill:
    ts: int
    side: Literal["buy", "sell"]
    px: float
    qty: int
    fee_usd: float
    model: str
    kind: Literal["market", "stop"] = "market"  # the kind of order it came from
    reason: str = ""
    gapped: bool = False  # a stop whose bar opened beyond the level: this price was not available

    @property
    def signed_qty(self) -> int:
        return self.qty if self.side == "buy" else -self.qty


@dataclass(frozen=True)
class RestingOutcome:
    fills: tuple[tuple[OrderSpec, Fill], ...]
    cancelled: tuple[OrderSpec, ...]  # the other orders of a pair that filled
    voided: tuple[OrderSpec, ...]  # pairs with two triggers in one bar
    working: tuple[OrderSpec, ...]  # still resting after this bar


def triggers(order: OrderSpec, bar: Bar) -> bool:
    """Does this bar trade strictly through the stop's level?"""
    return bar.high > order.trigger_px if order.side == "buy" else bar.low < order.trigger_px


class BarFillModel:
    name = MODEL_NAME

    def __init__(self, root: str, fees: Fees | None = None) -> None:
        self.root = root
        self._fees = fees

    def _fee(self, qty: int, on: date) -> float:
        return self._fees.fees(self.root, qty, on) if self._fees is not None else 0.0

    def market(self, order: OrderSpec, bar: Bar, on: date) -> Fill:
        """Fill a market order decided at the end of `bar`."""
        if order.kind != "market":
            raise ValueError(f"not a market order: {order.kind}")
        return Fill(bar.ts_end, order.side, bar.close, order.qty, self._fee(order.qty, on), self.name, "market", order.reason)

    def resting(self, orders: Sequence[OrderSpec], bar: Bar, on: date) -> RestingOutcome:
        """Run the resting stop orders against one bar. Orders must have been placed before it."""
        for order in orders:
            if order.kind != "stop":
                raise NotImplementedError(f"the bar model rests stop orders only, got a {order.kind} order")
        hit = [triggers(order, bar) for order in orders]
        hits_in_pair = Counter(order.oco for order, triggered in zip(orders, hit, strict=True) if triggered and order.oco is not None)

        fills, cancelled, voided, working = [], [], [], []
        for order, triggered in zip(orders, hit, strict=True):
            in_pair = hits_in_pair.get(order.oco, 0) if order.oco is not None else 0
            if in_pair >= 2:
                voided.append(order)
            elif triggered:
                gapped = bar.open > order.trigger_px if order.side == "buy" else bar.open < order.trigger_px
                fee = self._fee(order.qty, on)
                fill = Fill(bar.ts_open, order.side, order.trigger_px, order.qty, fee, self.name, "stop", order.reason, gapped)
                fills.append((order, fill))
            elif in_pair == 1:
                cancelled.append(order)
            else:
                working.append(order)
        return RestingOutcome(tuple(fills), tuple(cancelled), tuple(voided), tuple(working))
