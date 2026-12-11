"""Fill model b (task C8): hand-worked fills from trades and quotes, then whole sessions against model a."""

import random
from datetime import date, datetime, timedelta, timezone

import numpy as np
import polars as pl
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from test_strategies import calendar_for

from imom.backtest import account, build_trades, check_accounting, run
from imom.core import INSTRUMENTS, NS_PER_MINUTE, Bar, OrderSpec
from imom.execution import BarFillModel, NoQuoteError, QuoteFillModel, QuoteTape, SessionQuotes, trigger_instant
from imom.strategy import OrbStrategy, sessions_from_calendar

DAY = date(2024, 7, 1)
T0 = 1_719_842_400 * 10**9  # 2024-07-01 14:00 UTC, 10:00 New York
MS = 1_000_000
NAN = float("nan")
BUY = OrderSpec("buy", 1, "stop", trigger_px=101.0, reason="up", oco="pair")
SELL = OrderSpec("sell", 1, "stop", trigger_px=99.0, reason="down", oco="pair")
BAR = Bar(T0, 9, 100.0, 100.0, 100.0, 100.0, 10)  # only its times matter to model b


def tape(records) -> QuoteTape:
    """records: (milliseconds after 10:00:00, trade price, bid before, ask before)."""
    return QuoteTape(
        np.array([T0 + ms * MS for ms, *_ in records], dtype=np.int64),
        np.array([r[1] for r in records], dtype=float),
        np.array([r[2] for r in records], dtype=float),
        np.array([r[3] for r in records], dtype=float),
    )


def model(records) -> QuoteFillModel:
    t = tape(records)
    return QuoteFillModel("NQ", lambda day: t)


# ------------------------------------------------------------------ stops

SWEEP = [
    (1000, 100.75, 100.50, 100.75),
    (2000, 101.00, 100.75, 101.00),  # trades at the level: a touch, not a break
    (3000, 101.25, 100.75, 101.00),  # one buyer sweeps 101.25 and 101.50; the quote before him was 100.75 / 101.00
    (3000, 101.50, 100.75, 101.00),
    (3000, 101.25, 100.75, 101.00),
    (4000, 101.25, 101.25, 101.75),  # a moment later someone sells at the bid; the ask stands at 101.75
]


def test_a_buy_stop_pays_the_worst_ask_seen_around_the_trigger():
    out = model(SWEEP).resting([BUY, SELL], BAR, DAY)
    ((order, fill),) = out.fills
    # Highest of: prices at the triggering instant (101.50), the ask before it (101.00), the ask after it (101.75).
    assert order is BUY and (fill.ts, fill.side, fill.px, fill.kind) == (T0 + 3000 * MS, "buy", 101.75, "stop")
    assert fill.model == "b: quotes, pessimistic" and fill.gapped is False and fill.reason == "up"
    assert out.cancelled == (SELL,) and out.voided == () and out.working == ()
    # Without a later record the sweep's own highest price is the bound.
    ((_, fill),) = model(SWEEP[:5]).resting([BUY], BAR, DAY).fills
    assert fill.px == 101.50


def test_the_triggering_instant_is_measured_without_filling_anything():
    # One seller sweeps from 100.75 down to 98.25 in a single instant; the level is 99.00.
    records = [(500, 99.25, 99.25, 99.50), (900, 100.75, 100.75, 101.00), (900, 99.00, 100.75, 101.00),
               (900, 98.75, 100.75, 101.00), (900, 98.25, 100.75, 101.00), (950, 98.50, 98.00, 98.50)]
    sizes = np.array([1, 5, 5, 3, 1, 2])
    t = tape(records)
    sized = QuoteTape(t.ts, t.price, t.bid, t.ask, sizes)
    seen = trigger_instant(sized, "sell", 99.0, T0, T0 + NS_PER_MINUTE)
    # Through the level: 3 contracts at 98.75 and 1 at 98.25. The two records at or above it count as records only.
    assert (seen.ts, seen.records, seen.contracts) == (T0 + 900 * MS, 4, 14)
    assert (seen.first_through, seen.worst) == (98.75, 98.25)
    assert seen.average_through == pytest.approx((3 * 98.75 + 98.25) / 4)
    # Around it: the next order comes 50 ms later and saw a bid of 98.00; the first order of the last second saw 99.25.
    assert (seen.ns_to_next, seen.next_quote, seen.quote_second_before) == (50 * MS, 98.0, 99.25)
    # A buy stop at 101.00 over the sweep used above: 101.25, 101.50, 101.25 in one instant, one contract each.
    seen = trigger_instant(tape(SWEEP), "buy", 101.0, T0, T0 + NS_PER_MINUTE)
    assert (seen.ts, seen.records, seen.contracts, seen.first_through, seen.worst) == (T0 + 3000 * MS, 3, 3, 101.25, 101.50)
    assert seen.average_through == pytest.approx(304.0 / 3)
    # The record at 2000 ms is the first of the last second; its ask was 101.00. The next one shows 101.75.
    assert (seen.ns_to_next, seen.next_quote, seen.quote_second_before) == (1000 * MS, 101.75, 101.00)
    # Nothing after the instant, and nothing else in its last second: the instant's own quote is the one before.
    alone = trigger_instant(tape(SWEEP[2:5]), "buy", 101.0, T0, T0 + NS_PER_MINUTE)
    assert (alone.ns_to_next, alone.next_quote, alone.quote_second_before) == (None, None, 101.00)
    # No trade through the level in the window: nothing to measure.
    assert trigger_instant(tape(SWEEP), "buy", 101.0, T0, T0 + 2500 * MS) is None
    assert trigger_instant(tape(SWEEP), "sell", 99.0, T0, T0 + NS_PER_MINUTE) is None
    # It agrees with the fill model on when, and the fill is never better than what it measures.
    ((_, fill),) = QuoteFillModel("NQ", lambda day: sized).resting([SELL], BAR, DAY).fills
    seen = trigger_instant(sized, "sell", 99.0, T0, T0 + NS_PER_MINUTE)
    assert fill.ts == seen.ts and fill.px == 98.0 <= seen.worst <= seen.average_through <= seen.first_through < 99.0


def test_a_touch_does_not_trigger():
    out = model(SWEEP[:2]).resting([BUY, SELL], BAR, DAY)
    assert out.fills == () and out.working == (BUY, SELL)


def test_a_sell_stop_mirrors_it_with_bids():
    records = [(1000, 98.75, 98.75, 99.00), (1500, 99.00, 98.50, 99.00)]
    ((_, fill),) = model(records).resting([SELL], BAR, DAY).fills
    assert (fill.side, fill.px, fill.ts) == ("sell", 98.50, T0 + 1000 * MS)  # lowest of 98.75, 98.75 and the next bid 98.50


def test_a_stop_never_fills_better_than_one_tick_beyond_its_level():
    records = [(1000, 101.25, 101.00, 101.25), (2000, 100.00, 100.00, 100.25)]  # the market falls straight back
    ((_, fill),) = model(records).resting([BUY], BAR, DAY).fills
    assert fill.px == 101.25


def test_within_a_pair_the_first_trigger_wins_even_inside_one_bar():
    records = [(1000, 101.25, 101.00, 101.25), (30000, 98.75, 98.75, 99.00)]  # up first, down half a minute later
    out = model(records).resting([BUY, SELL], BAR, DAY)
    ((order, fill),) = out.fills
    assert order is BUY and fill.px == 101.25 and out.cancelled == (SELL,) and out.voided == ()
    # The bar model sees one bar with both sides broken and voids the pair.
    wide = Bar(T0, 9, 100.0, 101.25, 98.75, 98.75, 2)
    assert BarFillModel("NQ").resting([BUY, SELL], wide, DAY).voided == (BUY, SELL)


def test_two_triggers_at_the_same_instant_cannot_be_ordered():
    records = [(1000, 101.25, NAN, NAN), (1000, 98.75, NAN, NAN)]
    out = model(records).resting([BUY, SELL], BAR, DAY)
    assert out.fills == () and out.voided == (BUY, SELL) and out.cancelled == () and out.working == ()


def test_stops_outside_a_pair_each_fill():
    alone_buy, alone_sell = OrderSpec("buy", 1, "stop", trigger_px=101.0), OrderSpec("sell", 2, "stop", trigger_px=99.0)
    records = [(1000, 101.25, 101.00, 101.25), (30000, 98.75, 98.75, 99.00), (31000, 98.75, 98.50, 98.75)]
    out = model(records).resting([alone_buy, alone_sell], BAR, DAY)
    assert [(f.side, f.px, f.qty) for _, f in out.fills] == [("buy", 101.25, 1), ("sell", 98.50, 2)]


def test_an_auction_print_can_trigger_but_its_crossed_quote_is_not_used():
    records = [(1000, 101.50, 101.75, 101.25), (2000, 101.25, 101.00, 101.25)]
    ((_, fill),) = model(records).resting([BUY], BAR, DAY).fills
    assert fill.px == 101.50  # the print itself and the next usable ask, 101.25: never the crossed 101.25 / 101.75


def test_only_the_bars_own_minute_is_searched():
    records = [(-1, 105.0, 104.75, 105.0), (60000, 105.0, 104.75, 105.0)]  # just before the bar opens, and exactly at its end
    out = model(records).resting([BUY, SELL], BAR, DAY)
    assert out.fills == () and out.working == (BUY, SELL)
    assert model([]).resting([BUY], BAR, DAY).working == (BUY,)
    assert model(SWEEP).resting([], BAR, DAY) == model([]).resting([], BAR, DAY)
    with pytest.raises(NotImplementedError, match="stop orders only"):
        model(SWEEP).resting([OrderSpec("buy", 1, "limit", limit_px=99.0)], BAR, DAY)


# ------------------------------------------------------------------ market orders

def test_a_market_order_gets_the_worse_quote_either_side_of_the_moment():
    # The bar ends at 60000 ms. Before it: a buyer lifts 100.50. After it: a seller hits 100.00.
    records = [(59000, 100.50, 100.25, 100.50), (61000, 100.00, 100.00, 100.25)]
    m = model(records)
    sell = m.market(OrderSpec("sell", 1, "market", reason="exit"), BAR, DAY)
    assert (sell.ts, sell.px, sell.kind, sell.reason) == (BAR.ts_end, 100.00, "market", "exit")  # lowest of 100.50, 100.25, 100.00
    assert m.market(OrderSpec("buy", 1, "market"), BAR, DAY).px == 100.50  # highest of 100.50, 100.50, 100.25


def test_after_a_sweep_the_swept_prices_bound_the_quote():
    # A seller sweeps 100.00 and 99.75 just before the moment; afterwards the quote is 99.50 / 99.75.
    records = [(59000, 100.00, 100.00, 100.25), (59000, 99.75, 100.00, 100.25), (61000, 99.75, 99.50, 99.75)]
    m = model(records)
    assert m.market(OrderSpec("sell", 1, "market"), BAR, DAY).px == 99.50
    assert m.market(OrderSpec("buy", 1, "market"), BAR, DAY).px == 100.25


def test_a_record_exactly_at_the_moment_counts_as_after_it():
    records = [(59000, 100.50, 100.25, 100.50), (60000, 100.75, 100.50, 100.75)]
    assert model(records).market(OrderSpec("buy", 1, "market"), BAR, DAY).px == 100.75
    assert model(records[:1]).market(OrderSpec("buy", 1, "market"), BAR, DAY).px == 100.50  # nothing after: the last instant alone


def test_no_record_no_fill():
    with pytest.raises(NoQuoteError):
        model([]).market(OrderSpec("buy", 1, "market"), BAR, DAY)
    with pytest.raises(ValueError, match="not a market order"):
        model(SWEEP).market(BUY, BAR, DAY)


def test_a_tape_must_be_in_time_order_and_rectangular():
    with pytest.raises(ValueError, match="time order"):
        tape([(2000, 100.0, 99.75, 100.0), (1000, 100.0, 99.75, 100.0)])
    with pytest.raises(ValueError, match="differ in length"):
        QuoteTape(np.array([1, 2]), np.array([1.0]), np.array([1.0]), np.array([1.0]))
    assert tape(SWEEP).size.tolist() == [1] * 6  # one contract per record unless sizes are given
    frame = pl.DataFrame(
        {
            "ts_event": pl.Series([datetime(2024, 7, 1, 14, 0, tzinfo=timezone.utc)]).cast(pl.Datetime("ns", "UTC")),
            "price": [100.0], "bid_px": pl.Series([None], dtype=pl.Float64), "ask_px": [100.25],
        }
    )
    built = QuoteTape.from_frame(frame)
    assert len(built) == 1 and built.ts[0] == T0 and np.isnan(built.ask[0]) and built.next_usable(0) is None
    assert QuoteTape.from_frame(frame.with_columns(pl.lit(7).alias("size"))).size.tolist() == [7]


# ------------------------------------------------------------------ whole sessions through the engine

def frame_of(rows) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "ts_event": pl.Series([r[0] for r in rows]).cast(pl.Datetime("ns", "UTC")),
            "price": [float(r[1]) for r in rows], "bid_px": [float(r[2]) for r in rows], "ask_px": [float(r[3]) for r in rows],
        }
    )


def bars_of(records: pl.DataFrame, open_ts: datetime, close_ts: datetime) -> pl.DataFrame:
    """One-minute bars built from the records themselves, the way the vendor builds them from trades."""
    return (
        records.filter((pl.col("ts_event") >= open_ts) & (pl.col("ts_event") < close_ts))
        .group_by(pl.col("ts_event").dt.truncate("1m").alias("ts_open"), maintain_order=True)
        .agg(
            pl.col("price").first().alias("open"), pl.col("price").max().alias("high"),
            pl.col("price").min().alias("low"), pl.col("price").last().alias("close"), pl.len().alias("volume"),
        )
        .with_columns(pl.lit(9, dtype=pl.UInt32).alias("instrument_id"))
    )


def both_models(records: pl.DataFrame, days):
    calendar = calendar_for(days)
    sessions = sessions_from_calendar(calendar)
    bars = pl.concat(bars_of(records, row["rth_open_ts"], row["rth_close_ts"]) for row in calendar.iter_rows(named=True))
    quotes = SessionQuotes(lambda day: records.filter(pl.col("ts_event").dt.date() == day), sessions)
    return run(OrbStrategy, BarFillModel("NQ"), bars, sessions), run(OrbStrategy, QuoteFillModel("NQ", quotes), bars, sessions)


def hand_built_session(day: date) -> pl.DataFrame:
    start = datetime(day.year, day.month, day.day, 13, 30, tzinfo=timezone.utc)

    def at(minute, second=10):
        return start + timedelta(minutes=minute, seconds=second)

    rows = []
    for m in range(30):  # the range: quiet at 100, one print at 101 and one at 99
        rows.append((at(m), 100.00, 100.00, 100.25))
    rows[5] = (at(5), 101.00, 100.75, 101.00)
    rows[10] = (at(10), 99.00, 99.00, 99.25)
    for m in range(30, 45):
        rows.append((at(m), 100.00, 100.00, 100.25))
    rows += [
        (at(45, 10), 101.00, 100.75, 101.00),  # a touch
        (at(45, 20), 101.25, 100.75, 101.00),  # a buyer sweeps through the level
        (at(45, 20), 101.50, 100.75, 101.00),
        (at(45, 30), 101.75, 101.50, 101.75),  # the ask a moment later
    ]
    for m in range(46, 389):
        rows.append((at(m), 102.00, 102.00, 102.25))
    rows.append((at(389, 50), 103.00, 102.75, 103.00))  # the last trade before the close lifts the ask
    rows.append((at(390, 5), 102.50, 102.50, 102.75))  # after the close the bid is 102.50
    return frame_of(rows)


def test_one_session_worked_by_hand_under_both_models():
    (a,), (b,) = both_models(hand_built_session(DAY), [DAY])
    assert [(f.side, f.px) for f in a.fills] == [("buy", 101.00), ("sell", 103.00)]  # at the level, then the last trade
    assert [(f.side, f.px) for f in b.fills] == [("buy", 101.75), ("sell", 102.50)]  # the ask after the sweep, then the bid after the close
    assert b.fills[0].ts - a.fills[0].ts == 20 * 10**9  # same minute: a stamps the bar's open, b the trade
    nq = INSTRUMENTS["NQ"]
    assert build_trades([a], run_id="a", instrument=nq)["gross_points"].to_list() == [2.0]
    assert build_trades([b], run_id="b", instrument=nq)["gross_points"].to_list() == [0.75]


def random_session(seed: int, day: date) -> pl.DataFrame:
    """A session of records on a quarter-point grid with a moving quote, sweeps, and a few records after the close.

    One session in six goes dead after the range (no break at all). In the others an
    occasional minute whips ten points up and ten points down, which gives the bar model
    its "both sides in one bar" case.
    """
    rng = random.Random(seed)
    start = datetime(day.year, day.month, day.day, 13, 30, tzinfo=timezone.utc)
    quiet = rng.random() < 1 / 6
    bid, rows = 100.0, []
    for m in range(395):  # five minutes past the close
        frozen = quiet and m >= 30
        whip = (not frozen) and 30 <= m < 390 and rng.random() < 0.004
        offsets = sorted(rng.sample(range(60_000), rng.randint(4, 5) if whip else rng.randint(2, 5)))
        for n, ms in enumerate(offsets):
            ts = start + timedelta(minutes=m, milliseconds=ms)
            spread = 0.25 * rng.randint(1, 3)
            if whip and n == 1:
                bid += 10.0
            elif whip and n == 2:
                bid -= 20.0
            elif whip and n == 3:
                bid += 10.0
            ask = bid + spread
            if frozen:
                rows.append((ts, bid, bid, ask))  # sellers at an unchanged bid: nothing can break
                continue
            buying = rng.random() < 0.5
            rows.append((ts, ask if buying else bid, bid, ask))
            if rng.random() < 0.08:  # the same order walks through one to three more prices
                for k in range(1, rng.randint(2, 4)):
                    rows.append((ts, ask + 0.25 * k if buying else bid - 0.25 * k, bid, ask))
            bid += 0.25 * rng.randint(-2, 2)
    return frame_of(rows)


@settings(max_examples=40, deadline=None)
@given(st.integers(min_value=0, max_value=2**32 - 1))
def test_model_b_is_never_better_than_model_a(seed):
    bars_runs, quote_runs = both_models(random_session(seed, DAY), [DAY])
    (a,), (b,) = bars_runs, quote_runs
    nq = INSTRUMENTS["NQ"]
    check_accounting(build_trades([b], run_id="b", instrument=nq), account([b], instrument=nq))
    if a.voided:
        return  # a bar broke both sides: a has no trade; b may have one, on whichever side came first
    assert len(a.fills) == len(b.fills) and not b.forced_exit
    for fa, fb in zip(a.fills, b.fills, strict=True):
        assert fa.side == fb.side and fa.kind == fb.kind
        worse = fb.px - fa.px if fb.side == "buy" else fa.px - fb.px
        if fa.kind == "stop":
            assert worse >= 0.25 and fa.ts <= fb.ts < fa.ts + NS_PER_MINUTE  # a tick or more beyond the level, same minute
        else:
            assert worse >= 0 and fb.ts == fa.ts


def test_the_random_sessions_reach_every_case():
    seen = {"trade": 0, "none": 0, "void in a": 0}
    for seed in range(80):
        (a,), _ = both_models(random_session(seed, DAY), [DAY])
        seen["void in a" if a.voided else "trade" if a.fills else "none"] += 1
    assert all(seen.values()), seen


def test_session_quotes_loads_each_day_once_and_keeps_the_minutes_after_the_close():
    records, calls = hand_built_session(DAY), []

    def load(day):
        calls.append(day)
        return records

    sessions = sessions_from_calendar(calendar_for([DAY]))
    quotes = SessionQuotes(load, sessions)
    first = quotes(DAY)
    assert quotes(DAY) is first and calls == [DAY]
    assert first.ts[0] == sessions[0].open_ns + 10 * 10**9 and first.ts[-1] == sessions[0].close_ns + 5 * 10**9
    assert len(SessionQuotes(load, sessions, minutes_after_close=0)(DAY)) == len(first) - 1
