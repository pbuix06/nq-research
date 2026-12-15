"""Replay a rule over bars and record what it decides, without filling anything.

This is not the backtester. It exists so that decisions can be compared between two runs,
above all between the full data and the data cut at some moment (the look-ahead tests).
The position a rule sees is supplied by the caller, since nothing is filled here.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import date

import polars as pl

from imom.core import Bar, OrderSpec, SessionInfo, Strategy
from imom.features.book import FeatureBook

_STAMP = pl.Datetime("ns", "UTC")


@dataclass(frozen=True)
class Decision:
    ts: int  # the decision time: the end of the bar the rule had just seen
    session_date: date
    order: OrderSpec


class ReplayContext:
    def __init__(self, session: SessionInfo, book: FeatureBook, position: Callable[[int], int]) -> None:
        self._session, self._book, self._position = session, book, position
        self._now = session.open_ns

    def at(self, now_ns: int) -> ReplayContext:
        self._now = now_ns
        return self

    def now(self) -> int:
        return self._now

    def position(self) -> int:
        return self._position(self._now)

    def session(self) -> SessionInfo:
        return self._session

    def feature(self, name: str) -> float:
        return self._book.get(self._session.session_date, name, self._now)


def bars_from_frame(frame: pl.DataFrame) -> Iterator[Bar]:
    """Rows of a bars table as `Bar` objects, in time order. A missing volume becomes 0."""
    columns = [
        pl.col("ts_open").cast(_STAMP).dt.epoch("ns").alias("ts"),
        pl.col("instrument_id").cast(pl.Int64) if "instrument_id" in frame.columns else pl.lit(0, dtype=pl.Int64).alias("instrument_id"),
        *(pl.col(c).cast(pl.Float64) for c in ("open", "high", "low", "close")),
        pl.col("volume").cast(pl.Int64) if "volume" in frame.columns else pl.lit(0, dtype=pl.Int64).alias("volume"),
    ]
    for ts, instrument_id, open_, high, low, close, volume in frame.sort("ts_open").select(columns).iter_rows():
        yield Bar(ts, instrument_id, open_, high, low, close, volume)


def sessions_from_calendar(calendar: pl.DataFrame) -> list[SessionInfo]:
    """Calendar rows (session_date, rth_open_ts, rth_close_ts, is_early_close) as `SessionInfo`."""
    rows = calendar.sort("session_date").select(
        "session_date",
        pl.col("rth_open_ts").cast(_STAMP).dt.epoch("ns"),
        pl.col("rth_close_ts").cast(_STAMP).dt.epoch("ns"),
        "is_early_close",
    )
    return [SessionInfo(*row) for row in rows.iter_rows()]


def replay_decisions(
    strategy: Strategy,
    bars: Iterable[Bar],
    sessions: list[SessionInfo],
    *,
    features: FeatureBook | None = None,
    position: Callable[[int], int] = lambda now: 0,
) -> list[Decision]:
    """Feed each session's cash-hours bars to the rule, in order; return every order with its time."""
    book = features if features is not None else FeatureBook()
    ordered = sorted(bars, key=lambda b: b.ts_open)
    decisions: list[Decision] = []
    i = 0
    for session in sorted(sessions, key=lambda s: s.open_ns):
        ctx = ReplayContext(session, book, position)
        while i < len(ordered) and ordered[i].ts_open < session.open_ns:
            i += 1
        while i < len(ordered) and ordered[i].ts_end <= session.close_ns:
            bar = ordered[i]
            for order in strategy.on_bar(bar, ctx.at(bar.ts_end)):
                decisions.append(Decision(bar.ts_end, session.session_date, order))
            i += 1
    return decisions
