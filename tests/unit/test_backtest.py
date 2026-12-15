"""The session loop and its accounting (task C9), on synthetic sessions only."""

import io
from dataclasses import replace
from datetime import date
from pathlib import Path

import polars as pl
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from test_orb_reference import CASES, DAYS, frame
from test_orb_reference import session_bars as flat_session
from test_strategies import CLOSE_CALENDAR, CLOSE_FEATURES, CLOSE_TAPE, E, calendar_for, random_walk_sessions

from imom.backtest import TRADE_COLUMNS, AccountingError, account, build_trades, check_accounting, run, run_session
from imom.core import INSTRUMENTS, LookaheadError
from imom.costs import FeeSchedule, TickFloor
from imom.execution import BarFillModel
from imom.features import FeatureBook
from imom.strategy import CloseMomentumStrategy, OrbStrategy, bars_from_frame, sessions_from_calendar

REPO = Path(__file__).resolve().parents[2]
FEES = FeeSchedule.load(REPO / "configs" / "fees.yaml")
NQ = INSTRUMENTS["NQ"]
FLOOR = TickFloor()
GOLDEN_BARS = frame([row for day, changes in CASES.items() for row in flat_session(day, changes)])
GOLDEN_SESSIONS = sessions_from_calendar(calendar_for(DAYS))


def orb_run(bars=GOLDEN_BARS, sessions=GOLDEN_SESSIONS, fees=FEES):
    return run(OrbStrategy, BarFillModel("NQ", fees), bars, sessions)


def orb_trades(slippage=FLOOR, fees=FEES):
    return build_trades(orb_run(fees=fees), run_id="golden-orb", instrument=NQ, slippage=slippage)


def close_run():
    return run(CloseMomentumStrategy, BarFillModel("NQ", FEES), CLOSE_TAPE, sessions_from_calendar(CLOSE_CALENDAR), features=FeatureBook(CLOSE_FEATURES))


def close_trades():
    opens = {s.session_date: s.open_ns for s in sessions_from_calendar(CLOSE_CALENDAR)}
    return build_trades(close_run(), run_id="golden-close", instrument=NQ, slippage=FLOOR, features=FeatureBook(CLOSE_FEATURES), open_ns=opens)


# ------------------------------------------------- golden trades: worked by hand, to the tick

def test_opening_range_trades_on_the_nine_hand_worked_sessions():
    trades = orb_trades()
    assert tuple(trades.columns) == TRADE_COLUMNS
    # Sessions 4 and 5 have no trade: both sides in one bar, and no break at all.
    assert trades["session_date"].to_list() == [DAYS[i] for i in (0, 1, 2, 5, 6, 7, 8)]
    assert trades["side"].to_list() == ["long", "short", "short", "long", "long", "long", "long"]
    assert trades["entry_px"].to_list() == [101.0, 99.0, 99.0, 101.0, 101.0, 101.0, 101.0]
    assert trades["exit_px"].to_list() == [103.0, 97.5, 99.5, 100.5, 100.0, 99.5, 101.75]
    assert trades["gross_points"].to_list() == [2.0, 1.5, -0.5, -0.5, -1.0, -1.5, 0.75]
    assert set(trades["entry_kind"].to_list()) == {"stop"} and set(trades["exit_kind"].to_list()) == {"market"}
    # Tick floor: 1.5 ticks for the stop + 0.5 for the exit = 2 ticks = 0.50 points.
    assert trades["slippage_points"].to_list() == pytest.approx([0.5] * 7)
    # Fees: 2.24 dollars a side, two sides, 20 dollars a point: 0.224 points.
    assert trades["fee_points"].to_list() == pytest.approx([0.224] * 7)
    assert trades["net_points"].to_list() == pytest.approx([1.276, 0.776, -1.224, -1.224, -1.724, -2.224, 0.026])
    assert trades["gross_usd"].to_list() == [40.0, 30.0, -10.0, -10.0, -20.0, -30.0, 15.0]
    assert trades["cost_usd"].to_list() == pytest.approx([14.48] * 7)
    assert trades["net_usd"].to_list() == pytest.approx([25.52, 15.52, -24.48, -24.48, -34.48, -44.48, 0.52])
    assert trades["gapped"].to_list() == [False, False, False, True, False, False, False]
    assert trades["forced_exit"].sum() == 0 and trades["range_unit"].null_count() == 7 and trades["net_ru"].null_count() == 7
    assert trades["cost_model"].unique().to_list() == ["tick floor"] and trades["fill_model"].unique().to_list() == ["a: bar, at the level"]


def test_sessions_without_a_trade_are_still_reported():
    runs = orb_run()
    assert [r.session_date for r in runs] == DAYS and [r.n_bars for r in runs] == [390] * 9
    assert [r.voided for r in runs] == [False, False, False, True, False, False, False, False, False]
    assert [len(r.fills) for r in runs] == [2, 2, 2, 0, 0, 2, 2, 2, 2]


def test_close_momentum_trades_in_range_units():
    trades = close_trades()
    # 2 June: r_rod +0.5, buy at 102 at 15:30, close at 103. 3 June: sell at 101, close at 101. 9 June: buy at 112, close at 112.
    assert trades["session_date"].to_list() == [E[1], E[2], E[6]]
    assert trades["side"].to_list() == ["long", "short", "long"]
    assert trades.select("entry_px", "exit_px").rows() == [(102.0, 103.0), (101.0, 101.0), (112.0, 112.0)]
    assert set(trades["entry_kind"].to_list()) == {"market"}
    assert trades["gross_points"].to_list() == [1.0, 0.0, 0.0]
    # Tick floor for two market orders: 1 tick = 0.25 points; fees 0.224 points.
    assert trades["cost_points"].to_list() == pytest.approx([0.474] * 3)
    assert trades["range_unit"].to_list() == [4.0, 4.0, 8.0]
    assert trades["gross_ru"].to_list() == pytest.approx([0.25, 0.0, 0.0])
    assert trades["cost_ru"].to_list() == pytest.approx([0.1185, 0.1185, 0.05925])
    assert trades["net_ru"].to_list() == pytest.approx([0.1315, -0.1185, -0.05925])
    # Entered when the bar ending 15:30 closed, out when the bar ending 16:00 closed.
    assert [(x - e).total_seconds() for e, x in zip(trades["entry_ts"].to_list(), trades["exit_ts"].to_list(), strict=True)] == [1800.0] * 3


# ------------------------------------------------- the accounting identities

def test_net_is_gross_minus_cost_and_the_trades_add_up_to_the_account():
    for runs, trades in ((orb_run(), orb_trades()), (close_run(), close_trades())):
        cash = account(runs, instrument=NQ, slippage=FLOOR)
        check_accounting(trades, cash)
        assert cash["open_position"] == 0 and cash["n_fills"] == 2 * trades.height
    cash = account(orb_run(), instrument=NQ, slippage=FLOOR)
    # Seven trades: gross 0.75 points = 15 dollars; fees 7 x 4.48; spread charge 7 x 2 ticks x 5 dollars.
    assert cash["traded_usd"] == pytest.approx(15.0) and cash["fees_usd"] == pytest.approx(31.36) and cash["spread_usd"] == pytest.approx(70.0)
    assert cash["equity_change_usd"] == pytest.approx(15.0 - 31.36 - 70.0)


def test_a_broken_table_or_a_lost_fill_is_caught():
    runs, trades = orb_run(), orb_trades()
    cash = account(runs, instrument=NQ, slippage=FLOOR)
    with pytest.raises(AccountingError, match="net is not gross minus cost"):
        check_accounting(trades.with_columns(pl.col("net_usd") + pl.when(pl.col("session_date") == DAYS[0]).then(1.0).otherwise(0.0)), cash)
    with pytest.raises(AccountingError, match="differ by"):
        check_accounting(trades.with_columns(pl.col("gross_usd") + 5.0, pl.col("net_usd") + 5.0), cash)
    with pytest.raises(AccountingError, match="round trips"):
        check_accounting(trades.head(6), cash)
    lost = [replace(runs[0], fills=runs[0].fills[:1]), *runs[1:]]  # the first session's exit goes missing
    with pytest.raises(AccountingError, match="contracts open"):
        check_accounting(trades, account(lost, instrument=NQ, slippage=FLOOR))
    with pytest.raises(AccountingError, match="open position"):
        build_trades(lost, run_id="x", instrument=NQ)


def test_without_a_cost_model_only_fees_are_charged_and_the_table_says_so():
    trades = orb_trades(slippage=None)
    assert trades["cost_model"].unique().to_list() == ["none"]
    assert trades["slippage_points"].to_list() == [0.0] * 7 and trades["cost_points"].to_list() == pytest.approx([0.224] * 7)
    check_accounting(trades, account(orb_run(), instrument=NQ, slippage=None))


def test_doubling_every_cost_never_improves_a_trade():
    cheap = orb_trades()
    doubled_fees = FeeSchedule(
        checked_on=FEES.checked_on,
        entries=[(date(2026, 7, 1), {"NQ": replace(FEES.breakdown("NQ", FEES.checked_on), commission=1.70, exchange=2.76, regulatory=0.02)})],
    )
    dear = orb_trades(slippage=TickFloor(half_spread_ticks=1.0, stop_extra_ticks=2.0), fees=doubled_fees)
    assert dear["gross_points"].to_list() == cheap["gross_points"].to_list()
    assert dear["cost_points"].to_list() == pytest.approx([2 * 0.724] * 7)
    assert all(d <= c for d, c in zip(dear["net_points"].to_list(), cheap["net_points"].to_list(), strict=True))


# ------------------------------------------------- determinism

def test_two_runs_give_byte_identical_tables():
    first, second = orb_trades(), orb_trades()
    assert first.equals(second) and first.write_csv() == second.write_csv()
    buffers = [io.BytesIO(), io.BytesIO()]
    first.write_parquet(buffers[0], compression="zstd")
    second.write_parquet(buffers[1], compression="zstd")
    assert buffers[0].getvalue() == buffers[1].getvalue()


def test_every_session_gets_a_fresh_rule():
    made = []

    def make():
        made.append(OrbStrategy())
        return made[-1]

    run(make, BarFillModel("NQ"), GOLDEN_BARS, GOLDEN_SESSIONS)
    assert len(made) == len(DAYS) and len({id(s) for s in made}) == len(DAYS)


# ------------------------------------------------- edges of the loop

def test_a_position_left_open_is_closed_by_the_engine_and_flagged():
    day = DAYS[7]  # long from 101; the bar that ends at the close is missing, so the rule never sends its exit
    rows = flat_session(day, {45: dict(high=102.0), 388: dict(close=99.75)})[:389]
    runs = run(OrbStrategy, BarFillModel("NQ", FEES), frame(rows), sessions_from_calendar(calendar_for([day])))
    assert runs[0].forced_exit is True and runs[0].n_bars == 389
    trades = build_trades(runs, run_id="x", instrument=NQ, slippage=FLOOR)
    assert trades.select("entry_px", "exit_px", "forced_exit").rows() == [(101.0, 99.75, True)]
    assert runs[0].fills[1].reason == "engine: position closed at the last bar of the session"
    check_accounting(trades, account(runs, instrument=NQ, slippage=FLOOR))


def test_a_session_without_bars_is_an_empty_run():
    runs = run(OrbStrategy, BarFillModel("NQ"), GOLDEN_BARS.filter(pl.col("ts_open").dt.date() != DAYS[2]), GOLDEN_SESSIONS)
    quiet = runs[2]
    assert (quiet.session_date, quiet.fills, quiet.n_bars, quiet.voided, quiet.forced_exit) == (DAYS[2], (), 0, False, False)
    assert build_trades(runs, run_id="x", instrument=NQ).height == 6
    assert build_trades([], run_id="x", instrument=NQ).columns == list(TRADE_COLUMNS)


def test_the_engine_refuses_bars_it_should_never_see():
    session = GOLDEN_SESSIONS[0]
    bars = list(bars_from_frame(frame(flat_session(DAYS[0]))))
    with pytest.raises(ValueError, match="time order"):
        run_session(OrbStrategy(), BarFillModel("NQ"), [bars[1], bars[0]], session)
    with pytest.raises(ValueError, match="outside the session"):
        run_session(OrbStrategy(), BarFillModel("NQ"), bars, GOLDEN_SESSIONS[1])
    with pytest.raises(ValueError, match="share a timestamp"):
        run(OrbStrategy, BarFillModel("NQ"), pl.concat([GOLDEN_BARS, GOLDEN_BARS.head(1)]), GOLDEN_SESSIONS)


def test_a_rule_that_looks_ahead_stops_the_run():
    def too_early():
        return CloseMomentumStrategy(minutes_before_close=31)

    with pytest.raises(LookaheadError):
        run(too_early, BarFillModel("NQ"), CLOSE_TAPE, sessions_from_calendar(CLOSE_CALENDAR), features=FeatureBook(CLOSE_FEATURES))


@settings(max_examples=30, deadline=None)
@given(st.integers(min_value=0, max_value=2**32 - 1))
def test_the_identities_hold_on_random_tapes(seed):
    days = DAYS[:3]
    runs = run(OrbStrategy, BarFillModel("NQ", FEES), random_walk_sessions(seed, days), sessions_from_calendar(calendar_for(days)))
    trades = build_trades(runs, run_id=f"seed-{seed}", instrument=NQ, slippage=FLOOR)
    check_accounting(trades, account(runs, instrument=NQ, slippage=FLOOR))
    assert not any(r.forced_exit for r in runs)
