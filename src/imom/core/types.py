"""The few types every layer shares: a bar, an order, a session, and what a rule may ask.

How a rule is driven (the conventions the engine built later must honour)
    - `Strategy.on_bar(bar, ctx)` is called once a bar has ended. `ctx.now()` is that bar's
      end, one minute after its `ts_open`.
    - A market order returned from `on_bar` is executed at that instant. The bar fill
      model prices it at the close of the bar that just ended.
    - A stop order returned from `on_bar` rests from that instant and can only be
      triggered by later bars. A rule therefore never sees the bar that fills its stop.
    - Orders sharing an `oco` name are alternatives: when one fills, the others are
      cancelled. Two of them triggering inside the same bar is the fill model's case to
      settle, because a bar does not say which came first.
    - Resting orders do not survive the session close.

Two additions to the interface in the implementation spec: `Context.session()` (a rule has
to know when its session opens and closes) and `OrderSpec.oco`. See DECISIONS D-028.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal, Protocol

NS_PER_MINUTE = 60_000_000_000


@dataclass(frozen=True)
class Bar:
    """One one-minute bar of one contract. Times are UTC nanoseconds."""

    ts_open: int
    instrument_id: int
    open: float
    high: float
    low: float
    close: float
    volume: int

    @property
    def ts_end(self) -> int:
        return self.ts_open + NS_PER_MINUTE


@dataclass(frozen=True)
class SessionInfo:
    """One cash session of the calendar: 09:30 New York to its close, as UTC nanoseconds."""

    session_date: date
    open_ns: int
    close_ns: int
    is_early_close: bool


@dataclass(frozen=True)
class OrderSpec:
    side: Literal["buy", "sell"]
    qty: int
    kind: Literal["stop", "market", "limit"]
    trigger_px: float | None = None
    limit_px: float | None = None
    reason: str = ""  # the rule that produced it, kept for attribution
    oco: str | None = None  # orders sharing this name cancel each other

    def __post_init__(self) -> None:
        if self.side not in ("buy", "sell"):
            raise ValueError(f"side must be buy or sell, got {self.side!r}")
        if self.kind not in ("stop", "market", "limit"):
            raise ValueError(f"kind must be stop, market or limit, got {self.kind!r}")
        if not isinstance(self.qty, int) or self.qty <= 0:
            raise ValueError("qty must be a positive whole number of contracts")
        if (self.kind == "stop") != (self.trigger_px is not None):
            raise ValueError("a stop order needs a trigger price, and only a stop order has one")
        if (self.kind == "limit") != (self.limit_px is not None):
            raise ValueError("a limit order needs a limit price, and only a limit order has one")


class LookaheadError(RuntimeError):
    """A rule asked for something that is not known yet at its decision time. Always a bug."""


class FeatureMissingError(LookupError):
    """The feature does not exist for this session (for example, no previous close). Not a bug."""


class Context(Protocol):
    def now(self) -> int: ...

    def position(self) -> int: ...

    def session(self) -> SessionInfo: ...

    def feature(self, name: str) -> float:
        """Raises LookaheadError if the feature is stamped later than `now()`,
        FeatureMissingError if it does not exist for the current session."""


class Strategy(Protocol):
    def on_bar(self, bar: Bar, ctx: Context) -> list[OrderSpec]: ...
