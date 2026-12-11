"""The session loop: bars in, fills out. Deterministic, one session at a time (task C9).

Order of events for every bar of a session's cash hours:

    1. Resting orders, all placed before this bar, are run against it by the fill model.
    2. The rule is shown the finished bar, at the bar's end, with the position as it now is.
    3. Market orders the rule returns are filled at that instant; stops start resting.

So a rule never sees a bar before deciding about it, and an order never fills in the bar
it was decided on, except a market order, which fills at the price the rule had just seen.

At the session close resting orders are dropped. If the rule still holds a position (it
sends its exit on the bar ending at the close, and that bar can be missing), the engine
closes it at the last bar's close and marks the session `forced_exit`. Nothing is ever
carried overnight.

Every session starts with a fresh rule from `make_strategy`, so no state can leak from
one session into the next.
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date

import polars as pl

from imom.core import Bar, OrderSpec, SessionInfo, Strategy
from imom.execution import BarFillModel, Fill
from imom.features import FeatureBook

FORCED_EXIT_REASON = "engine: position closed at the last bar of the session"
_STAMP = pl.Datetime("ns", "UTC")


@dataclass(frozen=True)
class SessionRun:
    session_date: date
    fills: tuple[Fill, ...]
    n_bars: int
    voided: bool  # a cancelling pair of stops was voided by a bar that hit both
    forced_exit: bool  # the engine, not the rule, closed the position


class _Context:
    def __init__(self, session: SessionInfo, book: FeatureBook) -> None:
        self._session, self._book = session, book
        self.now_ns = session.open_ns
        self.held = 0

    def now(self) -> int:
        return self.now_ns

    def position(self) -> int:
        return self.held

    def session(self) -> SessionInfo:
        return self._session

    def feature(self, name: str) -> float:
        return self._book.get(self._session.session_date, name, self.now_ns)


def run_session(
    strategy: Strategy, fill_model: BarFillModel, bars: Sequence[Bar], session: SessionInfo, book: FeatureBook | None = None
) -> SessionRun:
    """Run one rule over one session's cash-hours bars, given in time order."""
    ctx = _Context(session, book if book is not None else FeatureBook())
    on = session.session_date
    working: list[OrderSpec] = []
    fills: list[Fill] = []
    voided = False
    last: Bar | None = None
    for bar in bars:
        if bar.ts_open < session.open_ns or bar.ts_end > session.close_ns:
            raise ValueError(f"{on}: a bar outside the session's cash hours was passed to the engine")
        if last is not None and bar.ts_open <= last.ts_open:
            raise ValueError(f"{on}: bars are not in strictly increasing time order")
        last = bar

        outcome = fill_model.resting(working, bar, on)
        for _, fill in outcome.fills:
            ctx.held += fill.signed_qty
            fills.append(fill)
        voided = voided or bool(outcome.voided)
        working = list(outcome.working)

        ctx.now_ns = bar.ts_end
        for order in strategy.on_bar(bar, ctx):
            if order.kind == "market":
                fill = fill_model.market(order, bar, on)
                ctx.held += fill.signed_qty
                fills.append(fill)
            else:
                working.append(order)

    forced = False
    if ctx.held != 0:
        order = OrderSpec("sell" if ctx.held > 0 else "buy", abs(ctx.held), "market", reason=FORCED_EXIT_REASON)
        fill = fill_model.market(order, last, on)
        ctx.held += fill.signed_qty
        fills.append(fill)
        forced = True
    return SessionRun(on, tuple(fills), 0 if last is None else len(bars), voided, forced)


def run(
    make_strategy: Callable[[], Strategy],
    fill_model: BarFillModel,
    bars: pl.DataFrame,
    sessions: Sequence[SessionInfo],
    *,
    features: FeatureBook | None = None,
) -> list[SessionRun]:
    """Run the rule over every session given, in date order. Bars outside those sessions are ignored."""
    frame = bars.sort("ts_open").select(
        pl.col("ts_open").cast(_STAMP).dt.epoch("ns").alias("ts"),
        pl.col("instrument_id").cast(pl.Int64) if "instrument_id" in bars.columns else pl.lit(0, dtype=pl.Int64).alias("instrument_id"),
        *(pl.col(c).cast(pl.Float64) for c in ("open", "high", "low", "close")),
        pl.col("volume").cast(pl.Int64) if "volume" in bars.columns else pl.lit(0, dtype=pl.Int64).alias("volume"),
    )
    ts = frame["ts"].to_list()
    if len(set(ts)) != len(ts):
        raise ValueError("two bars share a timestamp; the engine needs one contract per minute")
    rows = frame.rows()
    book = features if features is not None else FeatureBook()
    results = []
    for session in sorted(sessions, key=lambda s: s.open_ns):
        lo, hi = bisect_left(ts, session.open_ns), bisect_left(ts, session.close_ns)
        results.append(run_session(make_strategy(), fill_model, [Bar(*row) for row in rows[lo:hi]], session, book))
    return results
