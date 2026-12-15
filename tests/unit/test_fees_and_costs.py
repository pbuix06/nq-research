from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from imom.core import INSTRUMENTS, instrument
from imom.costs import FeeError, FeeSchedule, MeasuredSpread, TickFloor, TradeCosts

REPO = Path(__file__).resolve().parents[2]
FEES = REPO / "configs" / "fees.yaml"


def ns(year, month, day, hour, minute, second=0) -> int:
    return int(datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc).timestamp()) * 10**9


# ------------------------------------------------------------------ contract constants

def test_contract_constants():
    assert (INSTRUMENTS["NQ"].tick_size, INSTRUMENTS["NQ"].multiplier, INSTRUMENTS["NQ"].tick_value) == (0.25, 20.0, 5.0)
    assert (INSTRUMENTS["MNQ"].tick_size, INSTRUMENTS["MNQ"].multiplier, INSTRUMENTS["MNQ"].tick_value) == (0.25, 2.0, 0.5)
    with pytest.raises(KeyError, match="no contract constants"):
        instrument("ES")


# ------------------------------------------------------------------ the fee table in the repository

def test_the_committed_fee_table_adds_up_to_the_brokers_worked_example():
    fees = FeeSchedule.load(FEES)
    nq = fees.breakdown("NQ", fees.checked_on)
    assert (nq.commission, nq.exchange, nq.regulatory) == (0.85, 1.38, 0.01)
    # The broker's own example for one E-mini contract on the check date: 0.85 + 1.38 + 0.00 + 0.01 = 2.24.
    assert nq.per_side == pytest.approx(2.24)
    mnq = fees.breakdown("MNQ", fees.checked_on)
    assert (mnq.commission, mnq.exchange, mnq.regulatory) == (0.25, 0.35, 0.01)
    assert mnq.per_side == pytest.approx(0.61)
    assert fees.broker == "Interactive Brokers" and isinstance(fees.checked_on, date)


def test_todays_fees_are_applied_to_all_of_history():
    fees = FeeSchedule.load(FEES)
    for day in (date(2010, 6, 8), date(2021, 12, 31), date(2026, 6, 23), fees.checked_on, date(2027, 6, 30)):
        assert fees.fees("NQ", 1, day) == pytest.approx(2.24)
    # The regulator's fee is scheduled to go back up on 1 July 2027.
    assert fees.fees("NQ", 1, date(2027, 7, 1)) == pytest.approx(2.25)
    assert fees.fees("MNQ", 3, date(2027, 7, 1)) == pytest.approx(3 * 0.62)


def test_fees_scale_with_contracts_and_refuse_nonsense():
    fees = FeeSchedule.load(FEES)
    assert fees.fees("NQ", 4, date(2024, 1, 2)) == pytest.approx(4 * 2.24)
    with pytest.raises(FeeError, match="qty"):
        fees.fees("NQ", 0, date(2024, 1, 2))
    with pytest.raises(FeeError, match="no entry for ES"):
        fees.fees("ES", 1, date(2024, 1, 2))


def write(tmp_path, text):
    path = tmp_path / "fees.yaml"
    path.write_text(text, encoding="utf-8")
    return path


GOOD = """
checked_on: 2026-12-11
schedule:
  - effective_from: 2026-07-01
    regulatory: 0.01
    contracts: {NQ: {commission: 0.85, exchange: 1.38}}
"""


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda t: t.replace("schedule:", "plan:"), "expected `checked_on` and `schedule`"),
        (lambda t: t.replace("regulatory: 0.01", "regulatory: -0.01"), "non-negative"),
        (lambda t: t.replace("commission: 0.85", "commission: cheap"), "non-negative"),
        (lambda t: t.replace("exchange: 1.38", "exchanges: 1.38"), "non-negative"),
        (lambda t: t.replace("effective_from: 2026-07-01", "effective_from: 2027-01-01"), "in force on the check date"),
        (lambda t: t.replace("effective_from: 2026-07-01", "effective_from: someday"), "not a date"),
        (lambda t: t.replace("    contracts: {NQ: {commission: 0.85, exchange: 1.38}}", "    contracts: {}"), "lists no contract"),
        (lambda t: t + t.split("schedule:")[1], "start on the same date"),
    ],
)
def test_a_malformed_fee_table_is_refused(tmp_path, change, message):
    assert FeeSchedule.load(write(tmp_path, GOOD)).fees("NQ", 1, date(2026, 12, 11)) == pytest.approx(2.24)
    with pytest.raises(FeeError, match=message):
        FeeSchedule.load(write(tmp_path, change(GOOD)))


# ------------------------------------------------------------------ the spec's tick floor

def test_the_tick_floor_is_the_specs_definition():
    floor = TickFloor()
    at = ns(2026, 6, 22, 14, 5)
    assert floor.ticks("market", at) == 0.5 and floor.ticks("stop", at) == 1.5
    # "One tick for crossing the spread over a round trip, one further tick for a stop entry."
    assert floor.ticks("market", at) + floor.ticks("market", at) == 1.0  # close momentum: market in, market out
    assert floor.ticks("stop", at) + floor.ticks("market", at) == 2.0  # opening range: stop in, market out
    with pytest.raises(ValueError, match="no cost defined"):
        floor.ticks("limit", at)


# ------------------------------------------------------------------ the measured spread

SUMMARY = [
    {"bucket": "09:30", "by_second": 2.4, "at_orders": 2.5},
    {"bucket": "10:00", "by_second": 2.0, "at_orders": 2.2},
    {"bucket": "15:00", "by_second": 1.8, "at_orders": 1.7},
    {"bucket": "15:30", "by_second": 1.6, "at_orders": 1.75},
]


def test_measured_cost_is_half_the_spread_of_the_orders_half_hour():
    model = MeasuredSpread(SUMMARY, column="by_second", stop_extra_ticks=1.0)
    # June: New York is four hours behind UTC.
    assert model.bucket_of(ns(2026, 6, 22, 13, 30)) == "09:30"
    assert model.bucket_of(ns(2026, 6, 22, 14, 29, 59)) == "10:00"
    assert model.ticks("market", ns(2026, 6, 22, 14, 15)) == pytest.approx(1.0)
    assert model.ticks("stop", ns(2026, 6, 22, 14, 15)) == pytest.approx(2.0)
    assert model.ticks("market", ns(2026, 6, 22, 19, 30)) == pytest.approx(0.8)  # 15:30:00, the entry of close momentum
    # January: five hours behind. 20:45 UTC is 15:45 in New York.
    assert model.bucket_of(ns(2026, 1, 5, 20, 45)) == "15:30"


def test_an_exit_at_the_close_uses_the_last_half_hour_and_gaps_use_the_one_before():
    model = MeasuredSpread(SUMMARY, column="by_second", stop_extra_ticks=1.0)
    assert model.spread_ticks(ns(2026, 6, 22, 20, 0)) == 1.6  # 16:00:00 exactly
    assert model.spread_ticks(ns(2026, 6, 22, 15, 10)) == 2.0  # 11:10: not in this small table, so the last one before it
    with pytest.raises(ValueError, match="no spread was measured before 09:30"):
        model.spread_ticks(ns(2026, 6, 22, 13, 29))


def test_the_measured_model_reproduces_the_medians_it_was_given():
    for column in ("by_second", "at_orders"):
        model = MeasuredSpread(SUMMARY, column=column, stop_extra_ticks=0.0)
        for row in SUMMARY:
            hour, minute = (int(x) for x in row["bucket"].split(":"))
            inside = ns(2026, 6, 22, hour + 4, minute, 7)
            assert 2 * model.ticks("market", inside) == pytest.approx(row[column])
            assert model.ticks("stop", inside) == model.ticks("market", inside)  # no allowance was asked for


def test_the_research_choices_have_no_default():
    with pytest.raises(TypeError):
        MeasuredSpread(SUMMARY)  # which column
    with pytest.raises(TypeError):
        MeasuredSpread(SUMMARY, column="by_second")  # which stop allowance
    with pytest.raises(ValueError, match="no 'median'"):
        MeasuredSpread(SUMMARY, column="median", stop_extra_ticks=1.0)
    with pytest.raises(ValueError, match="empty"):
        MeasuredSpread([], column="by_second", stop_extra_ticks=1.0)


# ------------------------------------------------------------------ everything in index points

def test_round_trip_cost_in_points_worked_by_hand():
    fees = FeeSchedule.load(FEES)
    ten, half_past_three, close = ns(2026, 6, 22, 14, 5), ns(2026, 6, 22, 19, 30), ns(2026, 6, 22, 20, 0)
    day = date(2026, 6, 22)

    nq = TradeCosts(INSTRUMENTS["NQ"], fees, TickFloor())
    assert nq.fee_points(day) == pytest.approx(2.24 / 20)  # 0.112 points a side
    assert nq.slippage_points("market", ten) == pytest.approx(0.125) and nq.slippage_points("stop", ten) == pytest.approx(0.375)
    # Opening range: 2 ticks = 0.50 points, plus two sides of fees = 0.224 points.
    assert nq.round_trip_points(entry="stop", entry_ts=ten, exit="market", exit_ts=close, on=day) == pytest.approx(0.724)
    # Close momentum: 1 tick = 0.25 points, plus 0.224.
    assert nq.round_trip_points(entry="market", entry_ts=half_past_three, exit="market", exit_ts=close, on=day) == pytest.approx(0.474)
    assert nq.fees("NQ", 2, day) == pytest.approx(4.48)

    # The micro contract pays less in dollars and more in points: 0.61 dollars a side is 0.305 points.
    mnq = TradeCosts(INSTRUMENTS["MNQ"], fees, TickFloor())
    assert mnq.round_trip_points(entry="stop", entry_ts=ten, exit="market", exit_ts=close, on=day) == pytest.approx(0.5 + 0.61)

    measured = TradeCosts(INSTRUMENTS["NQ"], fees, MeasuredSpread(SUMMARY, column="by_second", stop_extra_ticks=1.0))
    # Stop at 10:05: (2.0 / 2 + 1) ticks. Market at 16:00: 1.6 / 2 ticks. 2.8 ticks = 0.70 points, plus 0.224.
    assert measured.round_trip_points(entry="stop", entry_ts=ten, exit="market", exit_ts=close, on=day) == pytest.approx(0.924)


def test_costlier_inputs_never_make_a_trade_cheaper():
    fees = FeeSchedule.load(FEES)
    day, ten, close = date(2026, 6, 22), ns(2026, 6, 22, 14, 5), ns(2026, 6, 22, 20, 0)

    def cost(slippage):
        return TradeCosts(INSTRUMENTS["NQ"], fees, slippage).round_trip_points(entry="stop", entry_ts=ten, exit="market", exit_ts=close, on=day)

    assert cost(TickFloor(half_spread_ticks=1.0, stop_extra_ticks=2.0)) > cost(TickFloor())
    doubled = [{**row, "by_second": 2 * row["by_second"]} for row in SUMMARY]
    assert cost(MeasuredSpread(doubled, column="by_second", stop_extra_ticks=2.0)) > cost(MeasuredSpread(SUMMARY, column="by_second", stop_extra_ticks=1.0))
