"""The opening-range rule as an event-driven strategy (task C4). Frozen: no parameters to tune.

What it does, session by session:
    10:00   If all 30 bars of the range exist, place two resting stop orders that cancel
            each other: buy one contract above the range high, sell one below the range low.
    close   If a position is open on the bar that ends at the session close, close it
            with a market order.
Nothing else. No stop-loss, no second entry.

The stops are placed before any bar that could trigger them, so the rule cannot use
anything from the bar that fills it. Which bar triggers a stop, and the "both sides in one
bar voids the day" case, belong to the fill model; `opening_range.first_break` is the
test it applies.

If a range bar is missing, the session gets no orders. If the bar that ends at the close
is missing, this rule sends no exit; the engine closes the position and flags the session.

`range_start_minutes` moves the range window later in the session. The rule under study
uses 0. The time-shifted control (task D3) uses 90: range 11:00 to 11:29, orders at 11:30.
"""

from __future__ import annotations

from datetime import date

from imom.core import NS_PER_MINUTE, Bar, Context, OrderSpec

from .opening_range import OpeningRange

OCO_NAME = "orb"
ENTRY_REASON = "orb: stop at the opening-range level"
EXIT_REASON = "orb: exit at the session close"


class OrbStrategy:
    name = "orb"

    def __init__(self, *, range_minutes: int = 30, qty: int = 1, range_start_minutes: int = 0) -> None:
        if range_start_minutes < 0:
            raise ValueError("the range cannot start before the session opens")
        self.range_minutes = range_minutes
        self.range_start_minutes = range_start_minutes
        self.qty = qty
        self._day: date | None = None
        self._range: OpeningRange | None = None

    def on_bar(self, bar: Bar, ctx: Context) -> list[OrderSpec]:
        session = ctx.session()
        if session.session_date != self._day:
            self._day = session.session_date
            self._range = OpeningRange(session.open_ns + self.range_start_minutes * NS_PER_MINUTE, minutes=self.range_minutes)
        if bar.ts_open < session.open_ns or bar.ts_end > session.close_ns:
            return []  # outside cash hours

        orders: list[OrderSpec] = []
        self._range.add(bar)
        if bar.ts_end == session.open_ns + (self.range_start_minutes + self.range_minutes) * NS_PER_MINUTE:
            levels = self._range.levels
            if levels is not None:
                orders.append(OrderSpec("buy", self.qty, "stop", trigger_px=levels.high, reason=ENTRY_REASON, oco=OCO_NAME))
                orders.append(OrderSpec("sell", self.qty, "stop", trigger_px=levels.low, reason=ENTRY_REASON, oco=OCO_NAME))
        if bar.ts_end == session.close_ns:
            held = ctx.position()
            if held != 0:
                orders.append(OrderSpec("sell" if held > 0 else "buy", abs(held), "market", reason=EXIT_REASON))
        return orders
