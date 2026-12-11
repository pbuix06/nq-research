"""Fill model b: fills decided from trades and the best bid and ask (task C8). Pessimistic.

The records it reads: every trade, with the best bid and ask that stood just before the
order that caused it (`quotes_l1`). The quote after a trade is not in the data, so it has
to be bounded from what is. Model b always takes the worst bound it can see.

An "instant" below is all records sharing one timestamp: one incoming order, possibly
filled at several prices.

    stop order     Triggered by the first record that trades strictly through its level,
                   the same test the bar model applies to a whole bar. A buy stop is then
                   filled at the highest of: every price printed at the triggering
                   instant, the ask shown before that instant, and the ask shown before
                   the next instant. (After a buyer has swept through several prices the
                   ask is at least the last price he paid; the next record shows where it
                   stood a moment later.) A sell stop mirrors this with lows and bids.
                   So a stop never fills better than one tick beyond its level.
    market order   Decided at a bar's end. A buy is filled at the highest of: every price
                   printed at the last instant before that moment, the ask shown before
                   that instant, and the ask shown before the first instant at or after
                   the moment. A sell mirrors this.
    a pair         of stops sharing an `oco` name: the one triggered first fills, the
                   others are cancelled. Records can tell which came first, so the bar
                   model's void applies only when both are triggered at the same instant.

No latency is added: the stop is treated as resting at the exchange. Quotes that are
missing or crossed (auction prints) are not used as bounds; their trade prices still are.
Nothing depends on the order of records within one timestamp.

What "the worst price of the triggering instant" means in practice. When a watched level
breaks, the records show dozens of fills over many prices under one timestamp. They do
not say whether that is one large order or a chain of stop orders setting each other off.
If it is one order, a stop at the level is released only after that order is done and
gets what is left: the far end. If it is a chain, the stop is somewhere inside it. Model b
books the far end in both cases. The bar model books the level, which no stop can get:
the first trade through the level is already a tick beyond it. `trigger_instant` measures
the three points (first trade through, average through, worst) without filling anything.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date

import numpy as np
import polars as pl

from imom.core import Bar, OrderSpec, SessionInfo

from .bar_fill import Fees, Fill, RestingOutcome

MODEL_B_NAME = "b: quotes, pessimistic"
_STAMP = pl.Datetime("ns", "UTC")


class NoQuoteError(LookupError):
    """There is no record near the moment an order has to be filled."""


class QuoteTape:
    """Trade-and-quote records of one stretch of time, as arrays in time order."""

    def __init__(self, ts: np.ndarray, price: np.ndarray, bid: np.ndarray, ask: np.ndarray, size: np.ndarray | None = None) -> None:
        size = np.ones(len(ts), dtype=np.int64) if size is None else size
        if not (len(ts) == len(price) == len(bid) == len(ask) == len(size)):
            raise ValueError("the columns differ in length")
        if len(ts) > 1 and bool(np.any(np.diff(ts) < 0)):
            raise ValueError("records are not in time order")
        usable = bid < ask  # false when either side is missing
        self.ts = ts
        self.price = price
        self.size = size  # contracts per record; used for measurement, never for fills
        self.bid = np.where(usable, bid, np.nan)
        self.ask = np.where(usable, ask, np.nan)
        self._usable = np.flatnonzero(usable)

    @classmethod
    def from_frame(cls, frame: pl.DataFrame) -> QuoteTape:
        """`frame` needs ts_event, price, bid_px, ask_px, already in time order; `size` is taken if present."""
        return cls(
            frame["ts_event"].cast(_STAMP).dt.epoch("ns").to_numpy(),
            frame["price"].cast(pl.Float64).to_numpy(),
            frame["bid_px"].cast(pl.Float64).fill_null(float("nan")).to_numpy(),
            frame["ask_px"].cast(pl.Float64).fill_null(float("nan")).to_numpy(),
            frame["size"].cast(pl.Int64).to_numpy() if "size" in frame.columns else None,
        )

    def __len__(self) -> int:
        return len(self.ts)

    def first_at_or_after(self, ts_ns: int) -> int:
        return int(np.searchsorted(self.ts, ts_ns, side="left"))

    def instant(self, i: int) -> tuple[int, int]:
        """Index range of all records sharing the timestamp of record i."""
        return int(np.searchsorted(self.ts, self.ts[i], side="left")), int(np.searchsorted(self.ts, self.ts[i], side="right"))

    def next_usable(self, i: int) -> int | None:
        """The first record at index i or later that carries a usable quote."""
        k = int(np.searchsorted(self._usable, i, side="left"))
        return int(self._usable[k]) if k < len(self._usable) else None

    def bounds(self, lo: int, hi: int, *, buying: bool) -> list[float]:
        """What the records lo..hi-1 say a buyer (seller) could have had to pay (accept)."""
        quote = self.ask[lo:hi] if buying else self.bid[lo:hi]
        return [float(v) for v in (*self.price[lo:hi], *quote[~np.isnan(quote)])]


def _worst(values: list[float], *, buying: bool) -> float:
    return max(values) if buying else min(values)


@dataclass(frozen=True)
class TriggerInstant:
    """What the records show at the instant a stop level is first traded through. A measurement, not a fill."""

    ts: int
    records: int  # records sharing that timestamp, on either side of the level
    contracts: int  # their sizes added up
    first_through: float  # price of the first record strictly through the level (uses the file's order)
    average_through: float  # average price, weighted by size, of the records strictly through the level
    worst: float  # the price furthest through the level
    ns_to_next: int | None  # time from this instant to the next record; None if there is none
    next_quote: float | None  # the quote on the stop's side shown before the next record that has a usable one
    quote_second_before: float | None  # the same quote before the first order of the last second up to the trigger


def trigger_instant(tape: QuoteTape, side: str, level: float, start_ns: int, end_ns: int) -> TriggerInstant | None:
    """The instant in [start_ns, end_ns) at which a `side` stop at `level` is triggered, or None."""
    buying = side == "buy"
    lo, hi = tape.first_at_or_after(start_ns), tape.first_at_or_after(end_ns)
    through = tape.price[lo:hi] > level if buying else tape.price[lo:hi] < level
    if not bool(through.any()):
        return None
    i = lo + int(np.argmax(through))
    e_lo, e_hi = tape.instant(i)
    prices, sizes = tape.price[e_lo:e_hi], tape.size[e_lo:e_hi]
    beyond = prices > level if buying else prices < level
    quote = tape.ask if buying else tape.bid
    after = tape.next_usable(e_hi)
    before = tape.next_usable(tape.first_at_or_after(int(tape.ts[i]) - 1_000_000_000))
    return TriggerInstant(
        ts=int(tape.ts[i]),
        records=e_hi - e_lo,
        contracts=int(sizes.sum()),
        first_through=float(tape.price[i]),
        average_through=float((prices[beyond] * sizes[beyond]).sum() / sizes[beyond].sum()),
        worst=float(prices.max() if buying else prices.min()),
        ns_to_next=int(tape.ts[e_hi] - tape.ts[i]) if e_hi < len(tape) else None,
        next_quote=float(quote[after]) if after is not None else None,
        quote_second_before=float(quote[before]) if before is not None and before < e_hi else None,
    )


class QuoteFillModel:
    name = MODEL_B_NAME

    def __init__(self, root: str, quotes: Callable[[date], QuoteTape], fees: Fees | None = None) -> None:
        self.root = root
        self._quotes = quotes
        self._fees = fees

    def _fee(self, qty: int, on: date) -> float:
        return self._fees.fees(self.root, qty, on) if self._fees is not None else 0.0

    def market(self, order: OrderSpec, bar: Bar, on: date) -> Fill:
        """Fill a market order decided at the end of `bar`."""
        if order.kind != "market":
            raise ValueError(f"not a market order: {order.kind}")
        tape, buying, moment = self._quotes(on), order.side == "buy", bar.ts_end
        j = tape.first_at_or_after(moment)
        seen: list[float] = []
        if j > 0:
            seen += tape.bounds(*tape.instant(j - 1), buying=buying)
        after = tape.next_usable(j)
        if after is not None:
            seen.append(float(tape.ask[after] if buying else tape.bid[after]))
        if not seen:
            raise NoQuoteError(f"{on}: no record around the moment a market order had to be filled")
        return Fill(moment, order.side, _worst(seen, buying=buying), order.qty, self._fee(order.qty, on), self.name, "market", order.reason)

    def resting(self, orders: Sequence[OrderSpec], bar: Bar, on: date) -> RestingOutcome:
        """Run the resting stop orders against the records of one bar's minute."""
        for order in orders:
            if order.kind != "stop":
                raise NotImplementedError(f"the quote model rests stop orders only, got a {order.kind} order")
        if not orders:
            return RestingOutcome((), (), (), ())
        tape = self._quotes(on)
        lo, hi = tape.first_at_or_after(bar.ts_open), tape.first_at_or_after(bar.ts_end)
        prices = tape.price[lo:hi]
        first_hit: list[int | None] = []
        for order in orders:
            through = prices > order.trigger_px if order.side == "buy" else prices < order.trigger_px
            first_hit.append(lo + int(np.argmax(through)) if bool(through.any()) else None)

        # Within a pair only the earliest trigger counts; two at the same instant cannot be ordered.
        earliest: dict[str, int] = {}
        for order, i in zip(orders, first_hit, strict=True):
            if order.oco is not None and i is not None:
                earliest[order.oco] = min(earliest.get(order.oco, int(tape.ts[i])), int(tape.ts[i]))
        tied = Counter(
            order.oco for order, i in zip(orders, first_hit, strict=True)
            if order.oco is not None and i is not None and int(tape.ts[i]) == earliest[order.oco]
        )

        fills, cancelled, voided, working = [], [], [], []
        for order, i in zip(orders, first_hit, strict=True):
            in_pair = order.oco is not None and order.oco in earliest
            if in_pair and tied[order.oco] >= 2:
                voided.append(order)
            elif i is not None and (not in_pair or int(tape.ts[i]) == earliest[order.oco]):
                buying = order.side == "buy"
                e_lo, e_hi = tape.instant(i)
                seen = tape.bounds(e_lo, e_hi, buying=buying)
                after = tape.next_usable(e_hi)
                if after is not None:
                    seen.append(float(tape.ask[after] if buying else tape.bid[after]))
                fee = self._fee(order.qty, on)
                fills.append((order, Fill(int(tape.ts[i]), order.side, _worst(seen, buying=buying), order.qty, fee, self.name, "stop", order.reason)))
            elif in_pair:
                cancelled.append(order)
            else:
                working.append(order)
        return RestingOutcome(tuple(fills), tuple(cancelled), tuple(voided), tuple(working))


class SessionQuotes:
    """Hands the fill model one session's records at a time, keeping only the latest in memory.

    `load(day)` must return that trade date's `quotes_l1` rows in time order (for market data,
    a call to `imom.data.load_quotes`). Records are kept from the session's open until
    `minutes_after_close` after its close, so that an exit at the close can see the next quote.
    """

    def __init__(self, load: Callable[[date], pl.DataFrame], sessions: Sequence[SessionInfo], *, minutes_after_close: int = 5) -> None:
        self._load = load
        self._sessions = {s.session_date: s for s in sessions}
        self._pad_ns = minutes_after_close * 60 * 1_000_000_000
        self._day: date | None = None
        self._tape: QuoteTape | None = None

    def __call__(self, day: date) -> QuoteTape:
        if day != self._day:
            session = self._sessions[day]
            ts = pl.col("ts_event").cast(_STAMP).dt.epoch("ns")
            frame = self._load(day).filter((ts >= session.open_ns) & (ts < session.close_ns + self._pad_ns))
            self._day, self._tape = day, QuoteTape.from_frame(frame)
        return self._tape
