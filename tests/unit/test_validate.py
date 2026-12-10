from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import polars as pl
import pytest
from conftest import raw_frame

from imom.data import CHECKS, SealGuard, build_bars_1m, check_bars, load_partitions, screen_spikes, validate_bars
from imom.ledger import Ledger
from imom.market import load_calendar

REPO = Path(__file__).resolve().parents[2]
UTC = timezone.utc
TICK = 0.25


def walk(n, start=datetime(2024, 7, 1, 13, 30, tzinfo=UTC), seed=0, instrument=7, price=20000.0):
    """A clean synthetic contract: n consecutive minutes, closes moving at most three ticks a minute."""
    rng = np.random.default_rng(seed)
    close = price + TICK * np.cumsum(rng.integers(-3, 4, size=n))
    open_ = np.concatenate([[price], close[:-1]])
    return pl.DataFrame(
        {
            "ts_open": pl.Series([start + timedelta(minutes=i) for i in range(n)]).cast(pl.Datetime("ns", "UTC")),
            "instrument_id": pl.Series([instrument] * n, dtype=pl.UInt32),
            "open": open_,
            "high": np.maximum(open_, close) + TICK,
            "low": np.minimum(open_, close) - TICK,
            "close": close,
            "volume": pl.Series([5] * n, dtype=pl.UInt64),
        }
    )


def put(frame, i, **values):
    """Overwrite columns of row i."""
    index = pl.int_range(pl.len())
    return frame.with_columns(
        [pl.when(index == i).then(pl.lit(v, dtype=frame.schema[c])).otherwise(pl.col(c)).alias(c) for c, v in values.items()]
    )


def test_a_clean_series_scores_zero_everywhere():
    counts = check_bars(walk(500), tick=TICK)
    assert counts["rows"] == 500
    assert all(counts[name] == 0 for name in CHECKS)


@pytest.mark.parametrize(
    ("defect", "expected"),
    [
        (dict(high=1.0), "ohlc_inconsistent"),  # high below the body
        (dict(low=99999.0), "ohlc_inconsistent"),  # low above the body
        (dict(volume=0), "zero_volume"),
    ],
)
def test_each_planted_defect_is_caught_by_its_own_check(defect, expected):
    counts = check_bars(put(walk(200), 50, **defect), tick=TICK)
    assert counts[expected] == 1
    assert all(counts[name] == 0 for name in CHECKS if name != expected)


def test_off_grid_and_non_positive_prices_are_caught():
    off = walk(200)
    off = put(off, 50, close=off["close"][50] + 0.10, high=off["high"][50] + 1.0)
    assert check_bars(off, tick=TICK)["off_tick_grid"] == 1
    zero = put(walk(200), 50, low=0.0)
    counts = check_bars(zero, tick=TICK)
    assert counts["non_positive_price"] == 1 and counts["ohlc_inconsistent"] == 0
    # A grid that binary floating point cannot represent exactly must still work.
    tenths = walk(200).with_columns([(pl.col(c) * 0.4).round(1).alias(c) for c in ("open", "high", "low", "close")])
    assert check_bars(tenths, tick=0.1)["off_tick_grid"] == 0


def test_timestamp_defects_are_caught():
    frame = walk(200)
    shifted = put(frame, 50, ts_open=frame["ts_open"][50] + timedelta(seconds=30))
    assert check_bars(shifted, tick=TICK)["not_on_whole_minute"] == 1
    repeated = put(frame, 50, ts_open=frame["ts_open"][49])
    assert check_bars(repeated, tick=TICK)["out_of_order"] == 1


def jump_at(frame, i, points, persist):
    """Move the close of bar i by `points`; with `persist`, every later bar moves too."""
    index = pl.int_range(pl.len())
    affected = (index >= i) if persist else (index == i)
    cols = ("open", "high", "low", "close")
    out = frame.with_columns([pl.when(affected).then(pl.col(c) + points).otherwise(pl.col(c)).alias(c) for c in cols])
    # the jump bar opens where the previous bar closed
    return put(out, i, open=frame["open"][i], low=min(frame["low"][i], frame["open"][i]) if points > 0 else out["low"][i],
               high=out["high"][i] if points > 0 else max(frame["high"][i], frame["open"][i]))


def test_the_screen_is_silent_on_a_clean_series():
    assert screen_spikes(walk(4000), tick=TICK, window=1440).height == 0


def test_a_print_that_comes_straight_back_is_flagged_as_reverting():
    frame = jump_at(walk(4000), 3000, 60.0, persist=False)
    # bar 3001 opens back at the old level
    flagged = screen_spikes(frame, tick=TICK, window=1440)
    rows = {r["ts_open"]: r for r in flagged.iter_rows(named=True)}
    spike = rows[frame["ts_open"][3000]]
    assert spike["kind"] == "jump" and spike["reverts"] is True and spike["ratio"] > 20
    assert frame["ts_open"][3001] in rows and rows[frame["ts_open"][3001]]["reverts"] is False  # the way back is also a jump


def test_a_move_that_stays_is_flagged_as_not_reverting():
    frame = jump_at(walk(4000), 3000, -60.0, persist=True)
    (row,) = screen_spikes(frame, tick=TICK, window=1440).iter_rows(named=True)
    assert row["ts_open"] == frame["ts_open"][3000]
    assert (row["kind"], row["reverts"]) == ("jump", False)


def test_a_long_wick_is_flagged():
    frame = walk(4000)
    frame = put(frame, 3000, high=frame["high"][3000] + 80.0)
    (row,) = screen_spikes(frame, tick=TICK, window=1440).iter_rows(named=True)
    assert (row["kind"], row["reverts"]) == ("wick", True) and row["ts_open"] == frame["ts_open"][3000]


def test_session_breaks_and_rolls_are_never_compared():
    first = walk(2000)
    after_break = walk(2000, start=first["ts_open"][-1] + timedelta(hours=1), seed=1, price=20500.0)  # gap of 500 points
    assert screen_spikes(pl.concat([first, after_break]), tick=TICK, window=1440).height == 0
    new_contract = walk(2000, start=first["ts_open"][-1] + timedelta(minutes=1), seed=2, instrument=8, price=20250.0)
    assert screen_spikes(pl.concat([first, new_contract]), tick=TICK, window=1440).height == 0


def test_nothing_is_screened_before_a_full_window_exists():
    frame = jump_at(walk(4000), 500, 60.0, persist=True)
    assert screen_spikes(frame, tick=TICK, window=1440).height == 0


def test_validate_bars_writes_a_report_and_marks_cash_hours(make_raw, tmp_path):
    rows = [("2022-01-03 14:30", 7, 100.0), ("2022-01-03 14:31", 7, 100.25), ("2022-01-03 23:30", 7, 100.5)]
    data_root = tmp_path / "data"
    build_bars_1m(make_raw({"bars.parquet": raw_frame(rows)}), data_root / "curated", root="NQ")
    guard = SealGuard(load_partitions(REPO / "configs" / "partitions.yaml"), Ledger(tmp_path / "TRIAL_LEDGER.jsonl"))
    report = validate_bars("NQ", tick=TICK, guard=guard, data_root=data_root,
                           calendar=load_calendar(REPO / "configs" / "sessions_xnys.csv"), window=1)
    assert report["checks_total"]["rows"] == 3 and all(report["checks_total"][name] == 0 for name in CHECKS)
    assert set(report["checks_by_year"]) == {"2022"}
    assert report["screen"] == {"threshold": 20.0, "window": 1, "n_flagged": 0}
    assert (data_root / "curated" / "bars_1m" / "NQ" / "_validation.json").exists()
    assert guard.ledger.read() == []  # integrity work leaves no ledger row
