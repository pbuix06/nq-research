"""The close-momentum rule as an event-driven strategy (task C5). Frozen: no parameters to tune.

What it does, session by session:
    15:30   Read r_rod, the move from the previous 16:00 to now in range units. Buy one
            contract if it is positive, sell one if it is negative.
    16:00   Close the position with a market order.

With the bar fill model both orders execute at the close of the bar that just ended, so
the payoff is sign(r_rod) times the last half-hour's move: the quantity hypotheses H2a and
H2b are about.

No trade when r_rod does not exist for the session (no previous 16:00 price, a new
contract, an early close, no range unit yet) or is exactly zero. r_rod is stamped 15:30;
asking for it any earlier raises LookaheadError, which this rule never catches.
"""

from __future__ import annotations

from imom.core import NS_PER_MINUTE, Bar, Context, FeatureMissingError, OrderSpec

ENTRY_REASON = "close_momentum: sign of r_rod at 15:30"
EXIT_REASON = "close_momentum: exit at the session close"


class CloseMomentumStrategy:
    name = "close_momentum"

    def __init__(self, *, feature: str = "r_rod", minutes_before_close: int = 30, qty: int = 1) -> None:
        self.feature = feature
        self.minutes_before_close = minutes_before_close
        self.qty = qty

    def on_bar(self, bar: Bar, ctx: Context) -> list[OrderSpec]:
        session = ctx.session()
        orders: list[OrderSpec] = []
        if bar.ts_end == session.close_ns - self.minutes_before_close * NS_PER_MINUTE:
            try:
                signal = ctx.feature(self.feature)
            except FeatureMissingError:
                signal = 0.0
            if signal > 0:  # a not-a-number signal is neither above nor below zero: no trade
                orders.append(OrderSpec("buy", self.qty, "market", reason=ENTRY_REASON))
            elif signal < 0:
                orders.append(OrderSpec("sell", self.qty, "market", reason=ENTRY_REASON))
        if bar.ts_end == session.close_ns:
            held = ctx.position()
            if held != 0:
                orders.append(OrderSpec("sell" if held > 0 else "buy", abs(held), "market", reason=EXIT_REASON))
        return orders
