"""Fill model a (task C7): hand-computed fills, then whole trades against the reference."""

from datetime import date
from pathlib import Path

import polars as pl
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from test_orb_reference import CASES, DAYS, frame
from test_orb_reference import session_bars as flat_session
from test_strategies import calendar_for, random_walk_sessions

from imom.core import NS_PER_MINUTE, Bar, OrderSpec
from imom.costs import FeeSchedule
from imom.execution import BarFillModel, triggers
from imom.features import FeatureBook
from imom.strategy import Levels, OrbStrategy, bars_from_frame, first_break, first_break_trades, sessions_from_calendar
from imom.strategy.replay import ReplayContext

REPO = Path(__file__).resolve().parents[2]
FEES = FeeSchedule.load(REPO / "configs" / "fees.yaml")
DAY = date(2024, 7, 1)
T0 = 1_719_842_400 * 10**9  # 2024-07-01 14:00 UTC, 10:00 New York
BUY = OrderSpec("buy", 1, "stop", trigger_px=101.0, reason="up", oco="pair")
SELL = OrderSpec("sell", 1, "stop", trigger_px=99.0, reason="down", oco="pair")


def bar(minute=0, *, open_=100.0, high=100.0, low=100.0, close=100.0) -> Bar:
    return Bar(T0 + minute * NS_PER_MINUTE, 9, open_, high, low, close, 10)


def test_a_market_order_fills_at_the_close_of_the_bar_just_ended():
    model = BarFillModel("NQ", FEES)
    b = bar(5, close=100.75)
    fill = model.market(OrderSpec("sell", 2, "market", reason="exit"), b, DAY)
    assert (fill.ts, fill.side, fill.px, fill.qty) == (b.ts_end, "sell", 100.75, 2)
    assert fill.fee_usd == pytest.approx(2 * 2.24) and fill.model == "a: bar, at the level"
    assert fill.reason == "exit" and fill.gapped is False and fill.signed_qty == -2
    with pytest.raises(ValueError, match="not a market order"):
        model.market(BUY, b, DAY)


@pytest.mark.parametrize(
    ("high", "low", "expected"),
    [
        (101.25, 100.0, "buy fills"),
        (100.0, 98.75, "sell fills"),
        (101.0, 99.0, "nothing"),  # touching both levels triggers neither
        (101.25, 98.75, "void"),  # both in one bar
        (100.5, 99.5, "nothing"),
    ],
)
def test_a_pair_of_stops_against_one_bar(high, low, expected):
    model = BarFillModel("NQ")
    b = bar(3, high=high, low=low)
    out = model.resting([BUY, SELL], b, DAY)
    if expected == "buy fills":
        ((order, fill),) = out.fills
        assert order is BUY and (fill.ts, fill.side, fill.px, fill.qty, fill.fee_usd) == (b.ts_open, "buy", 101.0, 1, 0.0)
        assert out.cancelled == (SELL,) and out.voided == () and out.working == ()
    elif expected == "sell fills":
        ((order, fill),) = out.fills
        assert order is SELL and (fill.side, fill.px, fill.reason) == ("sell", 99.0, "down")
        assert out.cancelled == (BUY,) and out.working == ()
    elif expected == "void":
        assert out.fills == () and out.voided == (BUY, SELL) and out.cancelled == () and out.working == ()
    else:
        assert out.fills == () and out.working == (BUY, SELL) and out.voided == () and out.cancelled == ()
    # The trigger test is the detector's: one definition of "breaks the level".
    side = first_break(b, Levels(high=101.0, low=99.0))
    assert (triggers(BUY, b), triggers(SELL, b)) == (side in ("up", "both"), side in ("down", "both"))


def test_a_stop_is_booked_at_its_level_even_when_the_bar_opened_beyond_it():
    model = BarFillModel("NQ", FEES)
    ((_, fill),) = model.resting([BUY], bar(1, open_=101.5, high=102.0, low=101.5), DAY).fills
    assert fill.px == 101.0 and fill.gapped is True and fill.fee_usd == pytest.approx(2.24)
    ((_, fill),) = model.resting([BUY], bar(1, open_=100.5, high=102.0), DAY).fills
    assert fill.gapped is False
    ((_, fill),) = model.resting([SELL], bar(1, open_=98.0, high=98.0, low=97.0), DAY).fills
    assert fill.px == 99.0 and fill.gapped is True


def test_stops_outside_a_pair_fill_independently():
    alone_buy, alone_sell = OrderSpec("buy", 1, "stop", trigger_px=101.0), OrderSpec("sell", 3, "stop", trigger_px=99.0)
    out = BarFillModel("NQ").resting([alone_buy, alone_sell], bar(2, high=102.0, low=98.0), DAY)
    assert [(f.side, f.px, f.qty) for _, f in out.fills] == [("buy", 101.0, 1), ("sell", 99.0, 3)]
    assert out.voided == () and out.cancelled == ()


def test_only_stop_orders_can_rest():
    with pytest.raises(NotImplementedError, match="stop orders only"):
        BarFillModel("NQ").resting([OrderSpec("buy", 1, "limit", limit_px=99.0)], bar(), DAY)


# ---- whole sessions: the rule, this fill model and a plain loop, against the vectorised reference ----

def run_session(day_bars: pl.DataFrame, session, model: BarFillModel):
    """Resting orders see each bar first; then the rule sees the finished bar; market orders fill at its close."""
    state = {"position": 0}
    ctx = ReplayContext(session, FeatureBook(), lambda now: state["position"])
    strategy, working, fills = OrbStrategy(), [], []
    for b in bars_from_frame(day_bars):
        out = model.resting(working, b, session.session_date)
        for _, fill in out.fills:
            state["position"] += fill.signed_qty
            fills.append(fill)
        working = list(out.working)
        for order in strategy.on_bar(b, ctx.at(b.ts_end)):
            if order.kind == "market":
                fill = model.market(order, b, session.session_date)
                state["position"] += fill.signed_qty
                fills.append(fill)
            else:
                working.append(order)
    return fills, state["position"]


def trades_by_session(bars: pl.DataFrame, calendar: pl.DataFrame, model: BarFillModel):
    result = {}
    for session, row in zip(sessions_from_calendar(calendar), calendar.sort("session_date").iter_rows(named=True), strict=True):
        day_bars = bars.filter((pl.col("ts_open") >= row["rth_open_ts"]) & (pl.col("ts_open") < row["rth_close_ts"]))
        fills, position = run_session(day_bars, session, model)
        assert position == 0 and len(fills) in (0, 2)  # flat at the close; one round trip at most
        result[session.session_date] = fills
    return result


def payoff(fills) -> float | None:
    if not fills:
        return None
    entry, exit_ = fills
    return (exit_.px - entry.px) * entry.signed_qty


GOLDEN_BARS = frame([row for day, changes in CASES.items() for row in flat_session(day, changes)])


def test_hand_computed_trades_on_the_nine_golden_sessions():
    trades = trades_by_session(GOLDEN_BARS, calendar_for(DAYS), BarFillModel("NQ", FEES))
    entries = [trades[d][0].px if trades[d] else None for d in DAYS]
    exits = [trades[d][1].px if trades[d] else None for d in DAYS]
    sides = [trades[d][0].side if trades[d] else None for d in DAYS]
    # Worked by hand in test_orb_reference.py: range 99 to 101 on every day.
    assert sides == ["buy", "sell", "sell", None, None, "buy", "buy", "buy", "buy"]
    assert entries == [101.0, 99.0, 99.0, None, None, 101.0, 101.0, 101.0, 101.0]
    assert exits == [103.0, 97.5, 99.5, None, None, 100.5, 100.0, 99.5, 101.75]
    assert [payoff(trades[d]) for d in DAYS] == [2.0, 1.5, -0.5, None, None, -0.5, -1.0, -1.5, 0.75]
    assert [trades[d][0].gapped if trades[d] else None for d in DAYS] == [False, False, False, None, None, True, False, False, False]
    # Every trade pays the fee table twice.
    assert {round(sum(f.fee_usd for f in trades[d]), 2) for d in DAYS if trades[d]} == {4.48}
    # The break in the very last minute: entered and closed inside the same bar.
    last = trades[DAYS[8]]
    assert last[1].ts - last[0].ts == NS_PER_MINUTE


def agree_with_reference(bars: pl.DataFrame, calendar: pl.DataFrame):
    reference = first_break_trades(bars, calendar)
    trades = trades_by_session(bars, calendar, BarFillModel("NQ"))
    for row in reference.iter_rows(named=True):
        fills = trades[row["session_date"]]
        if row["payoff_points"] is None:
            assert fills == []
            continue
        entry, exit_ = fills
        assert entry.side == ("buy" if row["outcome"] == "long" else "sell")
        assert (entry.px, exit_.px) == (row["entry_px"], row["exit_px"])
        assert payoff(fills) == pytest.approx(row["payoff_points"], abs=1e-9)
        assert entry.ts == int(row["entry_ts"].timestamp()) * 10**9
        assert entry.gapped == row["opened_beyond_level"]


def test_trades_agree_with_the_reference_on_the_golden_sessions():
    agree_with_reference(GOLDEN_BARS, calendar_for(DAYS))


@settings(max_examples=40, deadline=None)
@given(st.integers(min_value=0, max_value=2**32 - 1))
def test_trades_agree_with_the_reference_on_random_tapes(seed):
    agree_with_reference(random_walk_sessions(seed, DAYS[:3]), calendar_for(DAYS[:3]))
