"""Decision rules.

`orb_reference` is the short vectorised version of the opening-range rule that the session
engine must match. `OrbStrategy` and `CloseMomentumStrategy` are the same kind of rule in
event-driven form: they see one finished bar at a time and answer with orders.
"""

from .close_momentum import CloseMomentumStrategy
from .opening_range import Levels, OpeningRange, first_break, first_break_after
from .orb import OrbStrategy
from .orb_reference import TRADE_COLUMNS, first_break_trades, summarise_trades
from .replay import Decision, bars_from_frame, replay_decisions, sessions_from_calendar

__all__ = [
    "TRADE_COLUMNS",
    "CloseMomentumStrategy",
    "Decision",
    "Levels",
    "OpeningRange",
    "OrbStrategy",
    "bars_from_frame",
    "first_break",
    "first_break_after",
    "first_break_trades",
    "replay_decisions",
    "sessions_from_calendar",
    "summarise_trades",
]
