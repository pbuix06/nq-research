"""The two rules in event-driven form (tasks C4 and C5), on synthetic tapes only."""

import random
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import polars as pl
import pytest
from conftest import TAPE_DAYS, at, make_calendar, random_tapes, session_bars
from hypothesis import given, settings
from hypothesis import strategies as st
from test_orb_reference import CASES, DAYS, frame
from test_orb_reference import session_bars as flat_session

from imom.core import LookaheadError, OrderSpec
from imom.features import FeatureBook, session_features
from imom.market import load_calendar
from imom.strategy import (
    CloseMomentumStrategy,
    Levels,
    OrbStrategy,
    bars_from_frame,
    first_break_after,
    first_break_trades,
    replay_decisions,
    sessions_from_calendar,
)

REPO = Path(__file__).resolve().parents[2]
UTC = timezone.utc
NS = 10**9
OUTCOME = {"up": "long", "down": "short", "both": "void_both_sides", None: "no_break"}


def ns(moment: datetime) -> int:
    return int(moment.timestamp()) * NS


def calendar_for(days):
    return load_calendar(REPO / "configs" / "sessions_xnys.csv").filter(pl.col("session_date").is_in(days))


def orders(decisions, day=None):
    return [(d.ts, d.order) for d in decisions if day is None or d.session_date == day]


# ---------------------------------------------------------------- the opening-range rule

GOLDEN_BARS = frame([row for day, changes in CASES.items() for row in flat_session(day, changes)])
GOLDEN_CALENDAR = calendar_for(DAYS)
BUY_STOP = OrderSpec("buy", 1, "stop", trigger_px=101.0, reason="orb: stop at the opening-range level", oco="orb")
SELL_STOP = OrderSpec("sell", 1, "stop", trigger_px=99.0, reason="orb: stop at the opening-range level", oco="orb")


def test_orb_places_one_cancelling_pair_of_stops_at_ten():
    decisions = replay_decisions(OrbStrategy(), bars_from_frame(GOLDEN_BARS), sessions_from_calendar(GOLDEN_CALENDAR))
    assert len(decisions) == 2 * len(DAYS)
    for day in DAYS:
        ten = ns(datetime(day.year, day.month, day.day, 14, 0, tzinfo=UTC))  # 10:00 New York in July
        assert orders(decisions, day) == [(ten, BUY_STOP), (ten, SELL_STOP)]


def break_of(day_bars: pl.DataFrame, levels: Levels, range_end: datetime):
    after = bars_from_frame(day_bars.filter(pl.col("ts_open") >= range_end))
    hit = first_break_after(after, levels)
    return (OUTCOME[None], None) if hit is None else (OUTCOME[hit[0]], hit[1].ts_open)


def compare_with_reference(bars: pl.DataFrame, calendar: pl.DataFrame):
    """The rule's levels plus the first-break test against the vectorised reference, session by session."""
    reference = first_break_trades(bars, calendar)
    decisions = replay_decisions(OrbStrategy(), bars_from_frame(bars), sessions_from_calendar(calendar))
    for row, session in zip(reference.iter_rows(named=True), calendar.sort("session_date").iter_rows(named=True), strict=True):
        placed = [d.order for d in decisions if d.session_date == row["session_date"]]
        assert [o.side for o in placed] == ["buy", "sell"]
        levels = Levels(high=placed[0].trigger_px, low=placed[1].trigger_px)
        assert (levels.high, levels.low) == (row["or_high"], row["or_low"])
        day_bars = bars.filter((pl.col("ts_open") >= session["rth_open_ts"]) & (pl.col("ts_open") < session["rth_close_ts"]))
        outcome, entry_ns = break_of(day_bars, levels, session["rth_open_ts"] + timedelta(minutes=30))
        assert outcome == row["outcome"]
        assert entry_ns == (None if row["entry_ts"] is None else ns(row["entry_ts"]))
    return reference


def test_orb_agrees_with_the_reference_on_the_nine_hand_worked_sessions():
    reference = compare_with_reference(GOLDEN_BARS, GOLDEN_CALENDAR)
    assert reference["outcome"].to_list() == [
        "long", "short", "short", "void_both_sides", "no_break", "long", "long", "long", "long",
    ]


def test_orb_closes_whatever_it_holds_on_the_last_bar():
    sessions = sessions_from_calendar(GOLDEN_CALENDAR)
    long_one = replay_decisions(OrbStrategy(), bars_from_frame(GOLDEN_BARS), sessions, position=lambda now: 1)
    exits = [(d.ts, d.order) for d in long_one if d.order.kind == "market"]
    assert [ts for ts, _ in exits] == [s.close_ns for s in sessions]
    assert {o for _, o in exits} == {OrderSpec("sell", 1, "market", reason="orb: exit at the session close")}
    short_two = replay_decisions(OrbStrategy(), bars_from_frame(GOLDEN_BARS), sessions, position=lambda now: -2)
    assert {d.order for d in short_two if d.order.kind == "market"} == {
        OrderSpec("buy", 2, "market", reason="orb: exit at the session close")
    }


def test_orb_places_nothing_when_a_range_bar_is_missing():
    rows = [r for i, r in enumerate(flat_session(DAYS[0], CASES[DAYS[0]])) if i != 7]  # 09:37 never traded
    rows += flat_session(DAYS[1], CASES[DAYS[1]])
    decisions = replay_decisions(OrbStrategy(), bars_from_frame(frame(rows)), sessions_from_calendar(calendar_for(DAYS[:2])))
    assert orders(decisions, DAYS[0]) == [] and len(orders(decisions, DAYS[1])) == 2


def test_orb_ignores_bars_outside_cash_hours():
    day = DAYS[0]
    before_open = dict(ts_open=datetime(day.year, day.month, day.day, 13, 29, tzinfo=UTC), open=100.0, high=500.0, low=1.0, close=100.0)
    bars = frame([before_open, *flat_session(day, CASES[day])])
    decisions = replay_decisions(OrbStrategy(), bars_from_frame(bars), sessions_from_calendar(calendar_for([day])))
    assert [d.order.trigger_px for d in decisions] == [101.0, 99.0]


def test_orb_on_an_early_close():
    day = date(2024, 7, 3)  # the stock exchange closed at 13:00 New York
    calendar = calendar_for([day])
    assert calendar["is_early_close"].to_list() == [True]
    session = sessions_from_calendar(calendar)[0]
    decisions = replay_decisions(OrbStrategy(), bars_from_frame(frame(flat_session(day, n=210))), [session], position=lambda now: 1)
    assert [(d.ts, d.order.kind) for d in decisions] == [
        (session.open_ns + 30 * 60 * NS, "stop"), (session.open_ns + 30 * 60 * NS, "stop"), (session.close_ns, "market"),
    ]


def random_walk_sessions(seed: int, days):
    """Sessions of 390 bars on a quarter-point grid.

    The odd wide bar gives days that break both sides at once; one session in six goes
    dead flat after the range, so that days without any break turn up too.
    """
    rng = random.Random(seed)
    rows = []
    for day in days:
        price = 100.0
        quiet = rng.random() < 1 / 6
        start = datetime(day.year, day.month, day.day, 13, 30, tzinfo=UTC)
        for m in range(390):
            open_ = price
            if quiet and m >= 30:
                high = low = price  # stays where the range left it, inside the range
            else:
                price = open_ + 0.25 * rng.randint(-2, 2)
                wide = 0.25 * rng.randint(4, 12) if rng.random() < 0.02 else 0.0
                high = max(open_, price) + 0.25 * rng.randint(0, 1) + wide
                low = min(open_, price) - 0.25 * rng.randint(0, 1) - wide
            rows.append(dict(ts_open=start + timedelta(minutes=m), open=open_, high=high, low=low, close=price))
    return frame(rows)


@settings(max_examples=40, deadline=None)
@given(st.integers(min_value=0, max_value=2**32 - 1))
def test_orb_agrees_with_the_reference_on_random_tapes(seed):
    compare_with_reference(random_walk_sessions(seed, DAYS[:3]), calendar_for(DAYS[:3]))


def test_the_random_tapes_reach_every_outcome():
    calendar = calendar_for(DAYS[:3])
    seen = set()
    for seed in range(60):
        seen |= set(first_break_trades(random_walk_sessions(seed, DAYS[:3]), calendar)["outcome"].to_list())
    assert seen == {"long", "short", "void_both_sides", "no_break"}


@settings(max_examples=40, deadline=None)
@given(st.integers(0, 2**32 - 1), st.integers(0, 2), st.integers(0, 390), st.sampled_from([0, 1, -1]))
def test_orb_decisions_do_not_change_when_later_bars_are_taken_away(seed, day_index, minute, held):
    days = DAYS[:3]
    bars, sessions = random_walk_sessions(seed, days), sessions_from_calendar(calendar_for(days))
    cut = sessions[day_index].open_ns + minute * 60 * NS

    def run(frame_):
        return replay_decisions(OrbStrategy(), bars_from_frame(frame_), sessions, position=lambda now: held)

    seen = bars.filter(pl.col("ts_open").dt.epoch("ns") + 60 * NS <= cut)  # bars that had ended by the cut
    assert run(seen) == [d for d in run(bars) if d.ts <= cut]


# ---------------------------------------------------------------- the close-momentum rule

E = TAPE_DAYS[:7]
CLOSE_TAPE = pl.concat(
    [
        session_bars(E[0], pre=100, p1000=100, p1530=100, p1600=100, high=104, low=100),  # range 4, sets the unit
        session_bars(E[1], pre=100, p1000=100, p1530=102, p1600=103, high=104, low=100),  # r_rod = (102 - 100) / 4 = +0.5
        session_bars(E[2], pre=103, p1000=103, p1530=101, p1600=101, high=105, low=101),  # r_rod = (101 - 103) / 4 = -0.5
        session_bars(E[3], pre=101, p1000=101, p1530=101, p1600=102, high=105, low=101),  # r_rod = 0
        session_bars(E[4], pre=102, p1000=102, high=103, low=101, early=True),  # early close: no r_rod
        session_bars(E[5], pre=102, p1000=102, p1530=105, p1600=110, high=110, low=102),  # no previous 16:00 price; range 8
        session_bars(E[6], pre=110, p1000=110, p1530=112, p1600=112, high=114, low=110),  # r_rod = (112 - 110) / 8 = +0.25
    ]
).with_columns(pl.col("close").alias("open"))
CLOSE_CALENDAR = make_calendar(E, early=(E[4],))
CLOSE_FEATURES = session_features(CLOSE_TAPE, CLOSE_CALENDAR, root="NQ", window=1)
ENTRY = "close_momentum: sign of r_rod at 15:30"


def close_decisions(strategy=None, position=lambda now: 0):
    return replay_decisions(
        strategy or CloseMomentumStrategy(), bars_from_frame(CLOSE_TAPE), sessions_from_calendar(CLOSE_CALENDAR),
        features=FeatureBook(CLOSE_FEATURES), position=position,
    )


def test_the_tape_has_the_signals_worked_out_above():
    r_rod = CLOSE_FEATURES.filter(pl.col("feature") == "r_rod")
    assert dict(zip(r_rod["session_date"].to_list(), r_rod["value"].to_list(), strict=True)) == {
        E[1]: 0.5, E[2]: -0.5, E[3]: 0.0, E[6]: 0.25,
    }


def test_close_momentum_trades_the_sign_of_r_rod_at_half_past_three():
    assert orders(close_decisions()) == [
        (ns(at(E[1], 19, 30)), OrderSpec("buy", 1, "market", reason=ENTRY)),
        (ns(at(E[2], 19, 30)), OrderSpec("sell", 1, "market", reason=ENTRY)),
        # 4 June: r_rod is zero. 5 June: early close. 8 June: no previous 16:00 price. No orders.
        (ns(at(E[6], 19, 30)), OrderSpec("buy", 1, "market", reason=ENTRY)),
    ]


def test_close_momentum_closes_whatever_it_holds_at_the_close():
    exits = [(d.ts, d.order) for d in close_decisions(position=lambda now: -1) if d.order.reason.endswith("session close")]
    closes = [ns(at(d, 17, 0)) if d == E[4] else ns(at(d, 20, 0)) for d in E]
    assert [ts for ts, _ in exits] == closes
    assert {o for _, o in exits} == {OrderSpec("buy", 1, "market", reason="close_momentum: exit at the session close")}


def test_asking_for_the_signal_a_minute_early_is_an_error_not_a_missing_value():
    with pytest.raises(LookaheadError):
        close_decisions(CloseMomentumStrategy(minutes_before_close=31))


@settings(max_examples=60, deadline=None)
@given(random_tapes(), st.sampled_from([0, 1, -1]))
def test_close_momentum_decisions_do_not_change_when_later_bars_are_taken_away(tape, held):
    bars, calendar, cut = tape
    bars = bars.with_columns(pl.col("close").alias("open"))
    sessions = sessions_from_calendar(calendar)

    def run(frame_):
        book = FeatureBook(session_features(frame_, calendar, root="NQ", window=2))  # features rebuilt from what is seen
        return replay_decisions(CloseMomentumStrategy(), bars_from_frame(frame_), sessions, features=book, position=lambda now: held)

    seen = bars.filter(pl.col("ts_open") + timedelta(minutes=1) <= cut)
    assert run(seen) == [d for d in run(bars) if d.ts <= ns(cut)]
